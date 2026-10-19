import os
import shutil
from pathlib import Path
from PyQt5.QtWidgets import (QTextEdit, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, 
                             QLabel, QLineEdit, QPushButton, QFileDialog, 
                             QMessageBox, QListWidget, QGroupBox, QInputDialog,
                             QSplitter)
from PyQt5.QtCore import Qt

from core.kit_manager import KitManager
from utils.path_manager import PathManager

try:
    from ui.annotation_ui import AnnotationUI
except ImportError:
    AnnotationUI = None


class TeacherUI(QWidget):
    """
    负责教师端套件配置维护与资源引入的用户界面
    """
    def __init__(self):
        super().__init__()
        self.kit_manager = KitManager()
        self.current_kit_id = None
        
        self.init_ui()
        self.refresh_kit_list()

    def init_ui(self):
        self.setWindowTitle("PCB 智能评估系统教师端")
        self.resize(800, 600)
        
        main_layout = QHBoxLayout(self)

        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        
        self.kit_list_widget = QListWidget()
        self.kit_list_widget.currentRowChanged.connect(self.on_kit_selected)
        
        btn_create = QPushButton("➕ 新建套件")
        btn_create.clicked.connect(self.create_kit)
        
        btn_delete = QPushButton("🗑️ 删除选中套件")
        btn_delete.clicked.connect(self.delete_kit)
        btn_delete.setStyleSheet("color: red;")
        
        left_layout.addWidget(QLabel("<b>本地套件库</b>"))
        left_layout.addWidget(self.kit_list_widget)
        left_layout.addWidget(btn_create)
        left_layout.addWidget(btn_delete)

        right_panel = QWidget()
        self.right_layout = QVBoxLayout(right_panel)
        self.right_layout.setContentsMargins(10, 0, 0, 0)
        
        info_group = QGroupBox("套件基础信息")
        info_layout = QFormLayout()
        self.lbl_kit_id = QLabel("-")
        self.lbl_kit_name = QLabel("-")
        self.lbl_status = QLabel("-")
        info_layout.addRow("套件 ID:", self.lbl_kit_id)
        info_layout.addRow("套件名称:", self.lbl_kit_name)
        info_layout.addRow("当前状态:", self.lbl_status)
        info_group.setLayout(info_layout)
        self.right_layout.addWidget(info_group)

        files_group = QGroupBox("素材齐套状态与导入")
        files_layout = QVBoxLayout()
        
        self.btn_import_std_front = QPushButton("导入 标准成品图 (正面) [必填]")
        self.btn_import_std_front.clicked.connect(lambda: self.import_file("std_front", "Images (*.png *.jpg *.jpeg)"))
        
        self.btn_import_std_back = QPushButton("导入 标准成品图 (反面) [可选]")
        self.btn_import_std_back.clicked.connect(lambda: self.import_file("std_back", "Images (*.png *.jpg *.jpeg)"))
        
        self.btn_import_blank_front = QPushButton("导入 空白PCB图 (正面) [可选]")
        self.btn_import_blank_front.clicked.connect(lambda: self.import_file("blank_front", "Images (*.png *.jpg *.jpeg)"))
        
        self.btn_import_bom = QPushButton("导入 BOM清单 (CSV/Excel) [可选]")
        self.btn_import_bom.clicked.connect(lambda: self.import_file("bom", "BOM Files (*.csv *.xlsx *.xls)"))

        self.lbl_files_status = QLabel("齐套状态: 未知")
        self.lbl_files_status.setStyleSheet("color: #7f8c8d; margin-top: 10px;")

        files_layout.addWidget(self.btn_import_std_front)
        files_layout.addWidget(self.btn_import_std_back)
        files_layout.addWidget(self.btn_import_blank_front)
        files_layout.addWidget(self.btn_import_bom)
        files_layout.addWidget(self.lbl_files_status)
        files_group.setLayout(files_layout)
        self.right_layout.addWidget(files_group)

        self.bom_display_box = QGroupBox("BOM 解析结果摘要")
        bom_box_layout = QVBoxLayout()
        self.bom_summary_text = QTextEdit()
        self.bom_summary_text.setReadOnly(True)
        self.bom_summary_text.setPlaceholderText("尚未上传BOM或无法解析内容")
        self.bom_summary_text.setStyleSheet("background-color: #f8f9fa; color: #2c3e50; font-family: Consolas, Monaco, monospace;")
        self.bom_summary_text.setMinimumHeight(150)
        bom_box_layout.addWidget(self.bom_summary_text)
        self.bom_display_box.setLayout(bom_box_layout)
        self.right_layout.addWidget(self.bom_display_box)

        actions_group = QGroupBox("标注与发布")
        actions_layout = QVBoxLayout()

        self.lbl_rules_status = QLabel("已标注元件数量: 0")
        
        self.btn_annotate = QPushButton("开始标注元件")
        self.btn_annotate.setMinimumHeight(40)
        self.btn_annotate.clicked.connect(self.open_annotation_ui)
        
        self.btn_publish = QPushButton("发布套件")
        self.btn_publish.setMinimumHeight(40)
        self.btn_publish.setStyleSheet("background-color: #27ae60; color: white; font-weight: bold;")
        self.btn_publish.clicked.connect(self.publish_kit)

        actions_layout.addWidget(self.lbl_rules_status)
        actions_layout.addWidget(self.btn_annotate)
        actions_layout.addWidget(self.btn_publish)
        actions_group.setLayout(actions_layout)
        self.right_layout.addWidget(actions_group)

        self.right_layout.addStretch()

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(left_panel)
        splitter.addWidget(right_panel)
        splitter.setSizes([250, 550])
        main_layout.addWidget(splitter)
        
        self.toggle_right_panel(False)

    def toggle_right_panel(self, enabled: bool):
        """统一管理编辑区域的可交互性"""
        for i in range(self.right_layout.count()):
            widget = self.right_layout.itemAt(i).widget()
            if widget:
                widget.setEnabled(enabled)

    def refresh_kit_list(self):
        """刷新套件树及其关联组件状态"""
        last_selected_id = self.current_kit_id
        
        self.kit_list_widget.blockSignals(True)
        self.kit_list_widget.clear()
        
        try:
            kits = self.kit_manager.list_kits()
            target_row = -1
            
            for i, k in enumerate(kits):
                status = k.get('status', 'draft')
                if status == 'ready':
                    status_icon = "🟢"
                elif status == 'annotating':
                    status_icon = "🔵"
                else:
                    status_icon = "🟠"
                    
                display_text = f"{status_icon} {k['kit_name']}"
                self.kit_list_widget.addItem(display_text)
                self.kit_list_widget.item(i).setData(Qt.UserRole, k['kit_id'])
                
                if k['kit_id'] == last_selected_id:
                    target_row = i
                    
            self.kit_list_widget.blockSignals(False)
            
            if target_row >= 0:
                self.kit_list_widget.setCurrentRow(target_row)
            else:
                self.on_kit_selected(-1)
                
        except Exception as e:
            self.kit_list_widget.blockSignals(False)
            QMessageBox.critical(self, "错误", f"读取套件库失败: {str(e)}")

    def on_kit_selected(self, index: int):
        """响应树列表选区更新"""
        if index < 0:
            self.current_kit_id = None
            self.toggle_right_panel(False)
            return

        item = self.kit_list_widget.item(index)
        self.current_kit_id = item.data(Qt.UserRole)
        
        try:
            config = self.kit_manager.get_kit_config(self.current_kit_id)
            self.update_detail_view(config)
            self.toggle_right_panel(True)
        except Exception as e:
            QMessageBox.critical(self, "错误", f"加载配置失败: {str(e)}")

    def update_detail_view(self, config: dict):
        """映射数据结构至展示组件"""
        self.lbl_kit_id.setText(config.get('kit_id', ''))
        self.lbl_kit_name.setText(config.get('kit_name', ''))
        
        status = config.get('status', 'draft')
        if status == 'ready':
            self.lbl_status.setText("<span style='color:green;font-weight:bold;'>Ready (已发布)</span>")
            self.btn_publish.setText("设为草稿 (下线)")
            self.btn_publish.setStyleSheet("background-color: #f39c12; color: white; font-weight: bold;")
        elif status == 'annotating':
            self.lbl_status.setText("<span style='color:blue;font-weight:bold;'>Annotating (标注中)</span>")
            self.btn_publish.setText("发布套件")
            self.btn_publish.setStyleSheet("background-color: #27ae60; color: white; font-weight: bold;")
        else:
            self.lbl_status.setText("<span style='color:orange;'>Draft (配置中)</span>")
            self.btn_publish.setText("发布套件")
            self.btn_publish.setStyleSheet("background-color: #27ae60; color: white; font-weight: bold;")

        rules = config.get('rules', {})
        components = rules.get('components', [])
        self.lbl_rules_status.setText(f"已标注元件数量: <b>{len(components)}</b>")

        files = config.get('files', {})
        rel_bom = files.get('bom')
        
        if rel_bom and self.current_kit_id:
            kit_dir = str(self.kit_manager.get_kit_path(self.current_kit_id))
            abs_bom_path = os.path.join(kit_dir, rel_bom)
            if os.path.exists(abs_bom_path):
                from core.bom_parser import BOMParser
                parsed = BOMParser.parse_bom(abs_bom_path)
                summary_str = BOMParser.format_summary_for_display(parsed.get('summary', []))
                self.bom_summary_text.setText(summary_str)
            else:
                self.bom_summary_text.setText("BOM 文件丢失")
        else:
            self.bom_summary_text.setText("暂无关联的BOM文件数据")

        file_status_text = "已就绪文件: "
        exists_list = []
        if files.get('std_front'): exists_list.append("标准正面")
        if files.get('std_back'): exists_list.append("标准反面")
        if files.get('blank_front'): exists_list.append("空白正面")
        if files.get('bom'): exists_list.append("BOM")
        
        self.lbl_files_status.setText(file_status_text + (", ".join(exists_list) if exists_list else "无"))

    def create_kit(self):
        """触发新建套件流程"""
        
        dialog = QInputDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        dialog.setWindowTitle("新建套件")
        dialog.setLabelText("请输入套件名称：")
        ok = dialog.exec_() == QInputDialog.Accepted
        kit_name = dialog.textValue()

        if not ok or not kit_name.strip(): return

        try:
            self.kit_manager.create_kit(kit_name.strip())
            QMessageBox.information(self, "成功", "套件创建成功！")
            self.refresh_kit_list()
        except Exception as e:
            QMessageBox.critical(self, "错误", f"创建失败: {str(e)}")

    def delete_kit(self):
        """响应套件抹除确认流"""
        if not self.current_kit_id: return
        reply = QMessageBox.question(self, '危险操作', 
                                     f"确定要彻底删除套件 {self.current_kit_id} 吗？\n所有图片和配置将被抹除！",
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply == QMessageBox.Yes:
            try:
                self.kit_manager.delete_kit(self.current_kit_id)
                self.current_kit_id = None
                self.refresh_kit_list()
                self.toggle_right_panel(False)
            except Exception as e:
                QMessageBox.critical(self, "错误", f"删除失败: {str(e)}")

    def import_file(self, file_key: str, file_filter: str):
        """
        桥接系统文件选择与内置文件拷贝逻辑

        Args:
            file_key (str): 内部约定的资源标识键
            file_filter (str): QT 原生文件过滤器约束
        """
        if not self.current_kit_id: return
        
        src_path, _ = QFileDialog.getOpenFileName(self, f"选择文件", "", file_filter)
        if not src_path: return

        try:
            kit_dir = self.kit_manager.get_kit_path(self.current_kit_id)
            if file_key == 'bom':
                target_dir = kit_dir / "bom"
                ext = Path(src_path).suffix
                filename = f"bom{ext}"
            else:
                target_dir = kit_dir / "images"
                ext = Path(src_path).suffix
                filename = f"{file_key}{ext}"
                
            target_dir.mkdir(parents=True, exist_ok=True)
            target_path = target_dir / filename

            shutil.copy2(src_path, target_path)

            config = self.kit_manager.get_kit_config(self.current_kit_id)
            if 'files' not in config:
                config['files'] = {}
            
            if file_key == 'bom':
                config['files'][file_key] = f"bom/{filename}"
            else:
                config['files'][file_key] = f"images/{filename}"
            
            if 'capabilities' not in config:
                config['capabilities'] = {}
            if file_key == 'std_back':
                config['capabilities']['has_std_back'] = True

            self.kit_manager.update_kit(self.current_kit_id, config)

            if file_key == 'bom':
                from core.bom_parser import BOMParser
                parsed = BOMParser.parse_bom(str(target_path))
                summary_str = BOMParser.format_summary_for_display(parsed.get('summary', []))
                self.bom_summary_text.setText(summary_str)
                QMessageBox.information(self, "提示", "BOM 文件解析完成！")
            else:
                QMessageBox.information(self, "成功", f"{file_key} 导入成功！")
                
            self.update_detail_view(config)

        except Exception as e:
            QMessageBox.critical(self, "错误", f"导入失败: {str(e)}")

    def open_annotation_ui(self):
        """激活专用组件区域提取器"""
        if not self.current_kit_id: return
            
        try:
            self.anno_window = AnnotationUI(kit_id=self.current_kit_id)
            self.anno_window.saved_success.connect(self.on_annotation_saved)
            self.anno_window.show()
        except Exception as e:
            QMessageBox.critical(self, "错误", f"无法启动标注工具: {str(e)}")

    def on_annotation_saved(self):
        """处理标注闭环反馈"""
        if self.current_kit_id:
            self.refresh_kit_list()

    def publish_kit(self):
        """执行套件配置下发就绪前检查并触发提审机制"""
        if not self.current_kit_id: return
        try:
            config = self.kit_manager.get_kit_config(self.current_kit_id)
            current_status = config.get('status', 'draft')
            
            if current_status == 'ready':
                config['status'] = 'draft'
                self.kit_manager.update_kit(self.current_kit_id, config)
                self.refresh_kit_list()
                return

            files = config.get('files', {})
            if not files.get('std_front'):
                raise ValueError("未导入标准成品图 (正面)！")
                
            rules = config.get('rules', {})
            if not rules.get('components'):
                raise ValueError("未包含任何有效的元件规则，请先进行标注！")

            config['status'] = 'ready'
            self.kit_manager.update_kit(self.current_kit_id, config)
            QMessageBox.information(self, "发布成功", "该套件已成功上线！")
            self.refresh_kit_list()
            
        except Exception as e:
            QMessageBox.warning(self, "发布被拒绝", str(e))