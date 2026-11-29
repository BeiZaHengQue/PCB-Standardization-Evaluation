import cv2
import numpy as np
from ultralytics import YOLO
import os
import datetime

MODEL_PATH = r"D:\78\runs\detect\train-3\weights\best.pt"
OUTPUT_PATH = r"文件夹"
CONF_THRES = 0.4
IOS_THRES  = 0.85           # ← IoS 阈值：越小越严格，1.0 表示只删"完全包含/完全重合"
                            # 想要"绝对不重叠"就设成 0.01（或直接判断 ios > 0）

class Mode_Component:
    def __init__(self, IMG_PATH: str, OUTPUT_PATH: str = OUTPUT_PATH):
        self.OUTPUT_PATH = OUTPUT_PATH
        self.IMG_PATH = IMG_PATH
        self.model = YOLO(MODEL_PATH)
        print(f"正在预测图片: {IMG_PATH} ...")
        self.results = self.model.predict(
            source=IMG_PATH,
            conf=CONF_THRES,
            iou=0.4,                 # 这里交给内置 NMS 先粗筛（同类），后面再 IoS 精筛
            agnostic_nms=False,      # 先不跨类别，交给下面 IoS 统一处理跨类别重叠
            save=False,
            verbose=False,
        )[0]
        self.boxes = self.results.boxes.xyxy.cpu().numpy()
        self.confs = self.results.boxes.conf.cpu().numpy()
        self.clses = self.results.boxes.cls.cpu().numpy()
        self.keep_indices = []

    def calculate_ios(self, box1, box2) -> float:
        """IoS = 交集 / 较小框面积。完全包含时 = 1.0"""
        x1 = max(box1[0], box2[0]); y1 = max(box1[1], box2[1])
        x2 = min(box1[2], box2[2]); y2 = min(box1[3], box2[3])
        inter = max(0, x2 - x1) * max(0, y2 - y1)
        a1 = (box1[2] - box1[0]) * (box1[3] - box1[1])
        a2 = (box2[2] - box2[0]) * (box2[3] - box2[1])
        smaller = min(a1, a2)
        return float(inter / smaller) if smaller > 0 else 0.0

    def remove_duplicates(self):
        """IoS 去重：一个元气键只留一个框，跨类别一起处理"""
        if len(self.boxes) == 0:
            print("没有检测到任何目标！")
            return
        print(f"模型原始预测框数量: {len(self.boxes)}")

        order = np.argsort(self.confs)[::-1]      # 置信度从高到低
        for i in order:
            keep = True
            for j in self.keep_indices:
                if self.calculate_ios(self.boxes[i], self.boxes[j]) > IOS_THRES:
                    keep = False
                    break
            if keep:
                self.keep_indices.append(i)

        print(f"IoS 去重后保留的框数量: {len(self.keep_indices)}")

    def save_image(self):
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
            cv2.putText(img, label, (x1, y1 - 10),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)

        if not os.path.exists(self.OUTPUT_PATH):
            os.makedirs(self.OUTPUT_PATH)
            print(f"📁 已自动创建文件夹: {self.OUTPUT_PATH}")

        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        final_save_path = os.path.join(self.OUTPUT_PATH, f"result_{timestamp}.jpg")

        if cv2.imwrite(final_save_path, img):
            print(f"✅ 图片保存成功！路径是: {final_save_path}")
        else:
            print("❌ 图片保存失败！请确保文件夹路径正确且有写入权限。")


if __name__ == "__main__":
    IMG_PATH = r"D:\78\img_p\fd4808c2632ffd3c3ad42224bd288042.jpg"
    detector = Mode_Component(IMG_PATH=IMG_PATH)
    detector.remove_duplicates()
    detector.save_image()