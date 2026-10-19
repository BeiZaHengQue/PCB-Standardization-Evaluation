import cv2
import numpy as np
import logging
from typing import Tuple, Optional
from utils.path_manager import PathManager

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

class ImageAlignmentError(Exception):
    """
    图像对齐异常类。
    """
    pass

class PCBAligner:
    """
    PCB 图像对齐与透视矫正处理器。
    """
    
    def __init__(self, max_image_size: int = 2000):
        """
        初始化对齐器参数

        Args:
            max_image_size (int): 允许的最大图像边长，防止计算过载
        """
        self.sift = cv2.SIFT_create(nfeatures=5000)
        
        FLANN_INDEX_KDTREE = 1
        index_params = dict(algorithm=FLANN_INDEX_KDTREE, trees=5)
        search_params = dict(checks=50)
        self.flann = cv2.FlannBasedMatcher(index_params, search_params)
        
        self.max_image_size = max_image_size

    def _resize_image(self, image: np.ndarray) -> np.ndarray:
        """
        限制图像最大尺寸

        Args:
            image (np.ndarray): 输入图像

        Returns:
            np.ndarray: 缩放后的图像
        """
        h, w = image.shape[:2]
        if max(h, w) > self.max_image_size:
            scale = self.max_image_size / max(h, w)
            new_w, new_h = int(w * scale), int(h * scale)
            return cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_AREA)
        return image

    def _preprocess(self, image: np.ndarray) -> np.ndarray:
        """
        图像预处理：转灰度、对比度均衡及亮度归一化

        Args:
            image (np.ndarray): 输入图像

        Returns:
            np.ndarray: 预处理后的单通道图像
        """
        if len(image.shape) == 3:
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        else:
            gray = image.copy()

        # 显示灰度化对比图
        # cv2.imwrite("debug_preprocess_before.jpg", image)
        # cv2.imwrite("debug_preprocess_after.jpg", gray)
            
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        clahe_img = clahe.apply(gray)
        
        normalized_img = cv2.normalize(
            clahe_img, None, alpha=0, beta=255, 
            norm_type=cv2.NORM_MINMAX, dtype=cv2.CV_8U
        )
        return normalized_img

    def align_image(self, std_img_path: str, test_img_path: str) -> Tuple[np.ndarray, np.ndarray]:
        """
        将测试图像对齐到标准图像。

        Args:
            std_img_path (str): 标准参考图像路径
            test_img_path (str): 待测试图像路径

        Returns:
            Tuple[np.ndarray, np.ndarray]: 对齐后的图像数据与计算得出的单应性矩阵

        Raises:
            FileNotFoundError: 文件读取失败时抛出
            ImageAlignmentError: 特征点不足或矩阵计算失败时抛出
        """
        std_img = PathManager.cv_imread(std_img_path)
        test_img = PathManager.cv_imread(test_img_path)
        
        if std_img is None:
            raise FileNotFoundError(f"无法读取标准图: {std_img_path}")
        if test_img is None:
            raise FileNotFoundError(f"无法读取测试图: {test_img_path}")

        test_img = self._resize_image(test_img)

        gray_std = self._preprocess(std_img)
        gray_test = self._preprocess(test_img)

        kp_std, des_std = self.sift.detectAndCompute(gray_std, None)
        kp_test, des_test = self.sift.detectAndCompute(gray_test, None)

        if des_std is None or des_test is None:
            raise ImageAlignmentError("图像特征点过少，无法进行对比。")

        matches = self.flann.knnMatch(des_std, des_test, k=2)

        good_matches = []
        for m, n in matches:
            if m.distance < 0.7 * n.distance:
                good_matches.append(m)

        logging.info(f"高质量特征匹配点对数量: {len(good_matches)}")

        MIN_MATCH_COUNT = 15
        if len(good_matches) < MIN_MATCH_COUNT:
            raise ImageAlignmentError(f"对齐失败：特征点不足。找到 {len(good_matches)} 个，需要 {MIN_MATCH_COUNT} 个。")

        src_pts = np.float32([kp_std[m.queryIdx].pt for m in good_matches]).reshape(-1, 1, 2)
        dst_pts = np.float32([kp_test[m.trainIdx].pt for m in good_matches]).reshape(-1, 1, 2)

        M, mask = cv2.findHomography(dst_pts, src_pts, cv2.RANSAC, 5.0)

        if M is None:
            raise ImageAlignmentError("无法计算透视变换矩阵，对齐失败。")

        h, w = std_img.shape[:2]
        aligned_img = cv2.warpPerspective(test_img, M, (w, h))

        return aligned_img, M

    def verify_alignment(self, std_img: np.ndarray, aligned_img: np.ndarray) -> np.ndarray:
        """
        生成伪彩色叠加图以验证对齐效果

        Args:
            std_img (np.ndarray): 标准图像
            aligned_img (np.ndarray): 对齐后的图像

        Returns:
            np.ndarray: 叠加后的验证图像
        """
        std_gray = cv2.cvtColor(std_img, cv2.COLOR_BGR2GRAY)
        aligned_gray = cv2.cvtColor(aligned_img, cv2.COLOR_BGR2GRAY)
        
        overlay = np.zeros_like(std_img)
        overlay[:, :, 2] = std_gray      
        overlay[:, :, 1] = aligned_gray  
        
        return overlay