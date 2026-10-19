import os
import numpy as np
from pathlib import Path
import cv2
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, 
                             QLabel, QLineEdit, QComboBox, QPushButton, 
                             QFileDialog, QMessageBox, QTextEdit, QGroupBox)
from PyQt5.QtCore import QThread, pyqtSignal

from core.kit_manager import KitManager
from core.cv_align import PCBAligner 
from core.region_evaluator import RegionEvaluator
from core.scoring_engine import ScoringEngine
from core.report_generator import ReportGenerator
from utils.path_manager import PathManager

class EvaluationWorker(QThread):
    """
    负责执行重计算任务（对齐计算、状态机评估）的后台线程，避免阻塞 UI
    """
    finished_signal = pyqtSignal(dict, str)
    error_signal = pyqtSignal(str)

    def __init__(self, student_info: dict, kit_config: dict, img_paths: dict):
        """
        初始化分析执行体。

        Args:
            student_info (dict): 评测人员的元数据信息
            kit_config (dict): 指定的套件配置集
            img_paths (dict): 各侧面上传图像路径
        """
        super().__init__()
        self.student_info = student_info
        self.kit_config = kit_config
        self.img_paths = img_paths

    def run(self):
        """实现具体的异步流水线逻辑。"""
        try:
            rules = self.kit_config.get('rules', {})
            components = rules.get('components', [])

            if not components:
                raise ValueError("套件规则为空，请联系老师先进行元件标注！")

            aligner = PCBAligner()
            evaluator = RegionEvaluator()
            scorer = ScoringEngine()
            reporter = ReportGenerator()

            all_eval_results = []
            kit_dir = str(KitManager().get_kit_path(self.kit_config['kit_id']))
            files_config = self.kit_config.get('files', {})

            blank_front_path = None
            blank_img_front = None
            blank_front_rel = files_config.get('blank_front') 
            if blank_front_rel:
                blank_front_path = os.path.join(kit_dir, blank_front_rel)
                if os.path.exists(blank_front_path):
                    blank_img_front = PathManager.cv_imread(blank_front_path)
            
            final_vis_img = None

            if 'front' in self.img_paths and self.img_paths['front']:
                std_front_rel = files_config.get('std_front')
                std_front_path = os.path.join(kit_dir, std_front_rel) if std_front_rel else None
                
                if not std_front_path or not os.path.exists(std_front_path):
                    raise FileNotFoundError("未找到正面标准图。")
              
                aligned_front, _ = aligner.align_image(std_front_path, self.img_paths['front'])
                
                # 图像对齐演示

                # before_img = PathManager.cv_imread(self.img_paths['front'])

                # h = max(before_img.shape[0], aligned_front.shape[0])

                # scale1 = h / before_img.shape[0]
                # scale2 = h / aligned_front.shape[0]

                # before_show = cv2.resize(
                #     before_img,
                #     (
                #         int(before_img.shape[1] * scale1),
                #         h
                #     )
                # )

                # after_show = cv2.resize(
                #     aligned_front,
                #     (
                #         int(aligned_front.shape[1] * scale2),
                #         h
                #     )
                # )
                
                # compare = np.hstack([
                #     before_show,
                #     after_show
                # ])

                # cv2.putText(
                #     compare,
                #     "Before Alignment",
                #     (20,100),
                #     cv2.FONT_HERSHEY_SIMPLEX,
                #     3,
                #     (0,255,255),
                #     12
                # )
                
                # cv2.putText(
                #     compare,
                #     "After Alignment",
                #     (before_show.shape[1]+20,100),
                #     cv2.FONT_HERSHEY_SIMPLEX,
                #     3,
                #     (0,255,0),
                #     12
                # )

                # cv2.namedWindow(
                #     "Alignment Demo",
                #     cv2.WINDOW_NORMAL
                # )

                # cv2.resizeWindow(
                #     "Alignment Demo",
                #     1400,
                #     700
                # )

                # cv2.imshow(
                #     "Alignment Demo",
                #     compare
                # )

                # cv2.waitKey(0)
                # cv2.destroyWindow("Alignment Demo")

                front_rules = [c for c in components if c.get('side', 'front') == 'front']
                if front_rules:
                    std_img_front = PathManager.cv_imread(std_front_path)
                    
                    front_results, vis_front = evaluator.evaluate(
                        std_img_front, 
                        aligned_front, 
                        {'components': front_rules}, 
                        blank_img = blank_img_front
                    )
                    
                    all_eval_results.extend(front_results)
                    final_vis_img = vis_front

            if 'back' in self.img_paths and self.img_paths['back']:
                std_back_rel = files_config.get('std_back')
                if std_back_rel:
                    std_back_path = os.path.join(kit_dir, std_back_rel)
                    if os.path.exists(std_back_path):
                        aligned_back, _ = aligner.align_image(std_back_path, self.img_paths['back'])
                        back_rules = [c for c in components if c.get('side') == 'back']
                        if back_rules:
                            std_img_back = PathManager.cv_imread(std_back_path)
                            back_results, vis_back = evaluator.evaluate(std_img_back, aligned_back, {'components': back_rules})
                            all_eval_results.extend(back_results)
                            if final_vis_img is None:
                                final_vis_img = vis_back

            if final_vis_img is None:
                raise ValueError("未能生成检测图，请确认是否导入了标准图并进行了标注")

            score_result = scorer.calculate_scores(self.kit_config, all_eval_results)

            report_data = reporter.build_report_data(self.student_info, self.kit_config, score_result, final_vis_img)
            
            html_path = reporter.export_to_html(report_data)
            reporter.export_to_json(report_data)

            self.finished_signal.emit(report_data, str(html_path))

        except Exception as e:
            self.error_signal.emit(f"检测异常:\n{str(e)}")


class StudentUI(QWidget):
    """
    负责学生端评估工作流交互的用户界面
    """
    def __init__(self):
        super().__init__()
        self.kit_manager = KitManager()
        self.current_kit_config = None
        self.img_paths = {'front': None, 'back': None}
        self.html_report_path = None
        
        self.init_ui()
        self.load_kits()

    def init_ui(self):
        self.setWindowTitle("PCB 标准化智能评估系统")
        self.setMinimumWidth(550)
        
        main_layout = QVBoxLayout()

        kit_group = QGroupBox("一. 选择套件")
        kit_layout = QHBoxLayout()
        self.kit_combo = QComboBox()
        self.kit_combo.currentIndexChanged.connect(self.on_kit_changed)
        kit_layout.addWidget(QLabel("当前套件:"))
        kit_layout.addWidget(self.kit_combo, stretch=1)
        kit_group.setLayout(kit_layout)
        main_layout.addWidget(kit_group)

        info_group = QGroupBox("二. 学生信息")
        info_layout = QFormLayout()
        self.input_id = QLineEdit()
        self.input_name = QLineEdit()
        self.input_class = QLineEdit()
        info_layout.addRow("学号:", self.input_id)
        info_layout.addRow("姓名:", self.input_name)
        info_layout.addRow("班级:", self.input_class)
        info_group.setLayout(info_layout)
        main_layout.addWidget(info_group)

        upload_group = QGroupBox("三. 上传 PCB 照片")
        upload_layout = QFormLayout()
    
        self.btn_front = QPushButton("选择正面照片")
        self.btn_front.clicked.connect(lambda: self.select_image('front'))
        self.lbl_front = QLabel("未选择")
        upload_layout.addRow(self.btn_front, self.lbl_front)

        self.btn_back = QPushButton("选择反面照片")
        self.btn_back.clicked.connect(lambda: self.select_image('back'))
        self.lbl_back = QLabel("未选择")
        upload_layout.addRow(self.btn_back, self.lbl_back)
        
        self.btn_back.setVisible(False)
        self.lbl_back.setVisible(False)
        
        upload_group.setLayout(upload_layout)
        main_layout.addWidget(upload_group)

        self.btn_evaluate = QPushButton("开始评估")
        self.btn_evaluate.setMinimumHeight(45)
        self.btn_evaluate.setStyleSheet("background-color: #2c3e50; color: white; font-size: 14px; font-weight: bold;")
        self.btn_evaluate.clicked.connect(self.run_evaluation)
        main_layout.addWidget(self.btn_evaluate)

        self.result_text = QTextEdit()
        self.result_text.setReadOnly(True)
        self.result_text.setPlaceholderText("评测结果将显示在这里...")
        main_layout.addWidget(self.result_text)

        self.btn_open_report = QPushButton("📄 在浏览器中查看完整评估报告")
        self.btn_open_report.setEnabled(False)
        self.btn_open_report.clicked.connect(self.open_html_report)
        main_layout.addWidget(self.btn_open_report)

        self.setLayout(main_layout)

    def load_kits(self):
        """拉取已就绪可用的套件列表更新 UI"""
        self.kit_combo.clear()
        try:
            kits = self.kit_manager.list_kits()
            ready_kits = [k for k in kits if k.get('status') == 'ready']
            
            if not ready_kits:
                self.kit_combo.addItem("没有可用的评测套件")
                self.kit_combo.setEnabled(False)
                self.btn_evaluate.setEnabled(False)
                return

            self.kit_combo.addItem("请选择...", None)
            for k in ready_kits:
                self.kit_combo.addItem(f"{k['kit_name']} ({k['kit_id']})", k['kit_id'])
         
        except Exception as e:
            QMessageBox.critical(self, "错误", f"加载套件失败: {str(e)}")

    def on_kit_changed(self, index: int):
        """关联套件变更事件"""
        kit_id = self.kit_combo.itemData(index)
        if not kit_id:
            self.current_kit_config = None
            return

        try:
            self.current_kit_config = self.kit_manager.get_kit_config(kit_id)
            
            files_config = self.current_kit_config.get('files', {})
            has_back = bool(files_config.get('std_back'))
            
            self.btn_back.setVisible(has_back)
            self.lbl_back.setVisible(has_back)
            
            self.img_paths = {'front': None, 'back': None}
            self.lbl_front.setText("未选择")
            self.lbl_back.setText("未选择")
            self.result_text.clear()
            self.btn_open_report.setEnabled(False)
            
        except Exception as e:
            QMessageBox.warning(self, "警告", f"读取套件配置失败: {str(e)}")

    def select_image(self, side: str):
        """启动文件选择器以处理图片上传"""
        file_path, _ = QFileDialog.getOpenFileName(self, f"选择{side}面照片", "", "Images (*.png *.jpg *.jpeg)")
        if file_path:
            self.img_paths[side] = file_path
            target_lbl = self.lbl_front if side == 'front' else self.lbl_back
            target_lbl.setText(Path(file_path).name)

    def run_evaluation(self):
        """启动独立工作线程执行评估计算"""
        if not self.current_kit_config:
            QMessageBox.warning(self, "提示", "请先选择一个套件！")
            return
            
        student_id = self.input_id.text().strip()
        student_name = self.input_name.text().strip()
        
        if not student_id or not student_name:
            QMessageBox.warning(self, "提示", "学号和姓名不能为空！")
            return

        if not self.img_paths['front']:
            QMessageBox.warning(self, "提示", "必须上传正面 PCB 照片！")
            return

        student_info = {
            "student_id": student_id,
            "name": student_name,
            "class": self.input_class.text().strip()
        }

        self.btn_evaluate.setEnabled(False)
        self.btn_evaluate.setText("正在进行智能标准化评估，请稍候...")
        self.result_text.clear()
        self.btn_open_report.setEnabled(False)

        self.worker = EvaluationWorker(student_info, self.current_kit_config, self.img_paths)
        self.worker.finished_signal.connect(self.on_eval_finished)
        self.worker.error_signal.connect(self.on_eval_error)
        self.worker.start()

    def on_eval_finished(self, report_data: dict, html_path: str):
        """接收结果并更新展示状态"""
        self.btn_evaluate.setEnabled(True)
        self.btn_evaluate.setText("开始评估")
        
        self.html_report_path = html_path
        self.btn_open_report.setEnabled(True)

        overall_score = report_data.get('total_score', 0)
        failed_count = report_data.get('failed_count', 0)

        result_msg = f"✅ 智能标准化评估完成！\n\n"
        result_msg += f"【评估得分参考】: {overall_score} 分\n\n"
        
        if failed_count > 0:
            result_msg += f"❌ 发现 {failed_count} 处装配异常。\n\n"
            result_msg += "👇 可点击下方查看具体异常区域的红框标注！\n"
        else:
            result_msg += "🎉 未发现装配异常，你的板子非常标准！\n"

        self.result_text.setText(result_msg)
        
        self.btn_open_report.setStyleSheet("background-color: #e74c3c; color: white; font-size: 14px; font-weight: bold; padding: 10px;")

    def on_eval_error(self, error_msg: str):
        """捕获错误信号并还原按钮"""
        self.btn_evaluate.setEnabled(True)
        self.btn_evaluate.setText("开始评估")
        QMessageBox.critical(self, "评估失败", error_msg)

    def open_html_report(self):
        """使用外部系统默认浏览器打开报告"""
        import webbrowser
        if self.html_report_path and os.path.exists(self.html_report_path):
            webbrowser.open(f"file://{self.html_report_path}")