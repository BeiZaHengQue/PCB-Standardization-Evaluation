import cv2
import numpy as np
from ultralytics import YOLO
import os
import datetime
import time
MODEL_PATH = r"D:\78\runs\detect\train-3\weights\best.pt" # 你的模型路径
# IMG_PATH = r"D:\78\img_p\fd4808c2632ffd3c3ad42224bd288042.jpg" # 测试图片路径 (请确保路径正确)
OUTPUT_PATH = r"文件夹" # 结果保存路径
CONF_THRES = 0.4  # 置信度阈值
IOU_THRES = 0.4   # 去重阈值

class Mode_Component:
    def __init__(self, IMG_PATH: str = r"图片地址", OUTPUT_PATH: str = r"文件夹"):
        self.OUTPUT_PATH = OUTPUT_PATH
        self.IMG_PATH = IMG_PATH
        self.model = YOLO(MODEL_PATH)
        print(f"正在预测图片: {IMG_PATH} ...")
        self.results = self.model.predict(
            source=IMG_PATH, conf=CONF_THRES, save=False, verbose=False
        )[0]
        self.boxes = self.results.boxes.xyxy.cpu().numpy()
        self.confs = self.results.boxes.conf.cpu().numpy()
        self.clses = self.results.boxes.cls.cpu().numpy()
        self.keep_indices = []

    def calculate_iou(self, box1, box2) -> float:
        """计算两个框的交并比 (IoU)"""
        x1 = max(box1[0], box2[0])
        y1 = max(box1[1], box2[1])
        x2 = min(box1[2], box2[2])
        y2 = min(box1[3], box2[3])
        
        intersection = max(0, x2 - x1) * max(0, y2 - y1)
        area1 = (box1[2] - box1[0]) * (box1[3] - box1[1])
        area2 = (box2[2] - box2[0]) * (box2[3] - box2[1])
        union = area1 + area2 - intersection
        
        return float(intersection / union) if union > 0 else 0.0

    def remove_duplicates(self):
        """执行 NMS 去重逻辑"""
        if len(self.boxes) == 0:
            print("没有检测到任何目标！")
            return
        print(f"模型原始预测框数量: {len(self.boxes)}")
        sorted_indices = np.argsort(self.confs)[::-1] 
        
        for i in sorted_indices:
            keep = True
            for j in self.keep_indices:
                if self.clses[i] == self.clses[j] and self.calculate_iou(self.boxes[i], self.boxes[j]) > IOU_THRES:
                    keep = False
                    break
            if keep:
                self.keep_indices.append(i)
                
        print(f"去重后保留的框数量: {len(self.keep_indices)}")

    def save_image(self):
        """绘制并保存最终图片"""
        img = cv2.imread(self.IMG_PATH)
        if img is None:
            print(f"❌ 读取图片失败，请检查路径: {self.IMG_PATH}")
            return
        for idx in self.keep_indices:
            x1, y1, x2, y2 = map(int, self.boxes[idx])
            cls_id = int(self.clses[idx])
            conf = self.confs[idx]
            class_name = self.model.names[cls_id]
            cv2.rectangle(img, (x1, y1), (x2, y2), (0, 255, 0), 2)
            label = f"{class_name} {conf:.2f}"
            cv2.putText(img, label, (x1, y1 - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
        if not os.path.exists(self.OUTPUT_DIR):
            os.makedirs(self.OUTPUT_DIR)
            print(f"📁 已自动创建文件夹: {self.OUTPUT_DIR}")

        # 2. 生成时间戳：格式为 20231111_153045 (年月日_时分秒)
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        
        # 3. 组合最终的保存路径
        # 比如：D:\脚本\输出结果\result_20231111_153045.jpg
        final_save_path = os.path.join(self.OUTPUT_DIR, f"result_{timestamp}.jpg")

        # 4. 保存图片
        success = cv2.imwrite(final_save_path, img)
        if success:
            print(f"✅ 图片保存成功！路径是: {final_save_path}")
        else:
            print(f"❌ 图片保存失败！请确保文件夹路径正确且有写入权限。")

# ================= 主程序运行 =================
if __name__ == "__main__":
    # 实例化类
    detector = Mode_Component()
    # 去重
    detector.remove_duplicates()
    # 保存
    detector.save_image()