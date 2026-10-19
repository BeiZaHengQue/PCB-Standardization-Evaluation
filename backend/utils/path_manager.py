import os
import sys
from pathlib import Path
import cv2
import numpy as np

class PathManager:
    """
    管理全局依赖目录
    """
    
    @staticmethod
    def get_app_root() -> Path:
        """获取执行的根目录基准"""
        if getattr(sys, 'frozen', False):
            return Path(sys.executable).parent
        else:
            return Path(__file__).parent.parent

    @staticmethod
    def get_resource_path(*paths) -> Path:
        """拼接获取静态资源路径"""
        if getattr(sys, 'frozen', False):
            base_path = Path(sys._MEIPASS)
        else:
            base_path = PathManager.get_app_root()
        return base_path.joinpath(*paths)

    @staticmethod
    def get_user_data_path(*paths) -> Path:
        """获取应用生成的用户数据目录"""
        data_dir = PathManager.get_app_root().joinpath("data")
        data_dir.mkdir(parents=True, exist_ok=True)
        return data_dir.joinpath(*paths)

    @staticmethod
    def get_kits_dir() -> Path:
        """返回全局库套件存放根路径"""
        kits_dir = PathManager.get_user_data_path("kits")
        kits_dir.mkdir(parents=True, exist_ok=True)
        return kits_dir

    @staticmethod
    def cv_imread(file_path: str, flags=cv2.IMREAD_COLOR) -> np.ndarray:
        """
        确保 Windows 中文路径的图片安全读取
        """
        file_path = str(file_path)
        if not os.path.exists(file_path):
            return None
        # 通过 numpy 从二进制流读取，绕过 OpenCV 的路径字符集限制
        return cv2.imdecode(np.fromfile(file_path, dtype=np.uint8), flags)

    @staticmethod
    def cv_imwrite(file_path: str, img: np.ndarray) -> bool:
        """
        确保 Windows 中文路径的图片安全写入
        """
        file_path = str(file_path)
        ext = os.path.splitext(file_path)[1]
        is_success, im_buf_arr = cv2.imencode(ext, img)
        if is_success:
            im_buf_arr.tofile(file_path)
            return True
        return False