import os
import uuid
from PyQt5.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, 
                             QPushButton, QLabel, QGraphicsView, QGraphicsScene, 
                             QGraphicsRectItem, QGraphicsTextItem, QMessageBox, 
                             QDialog, QFormLayout, QComboBox, QToolBar)
from PyQt5.QtGui import QPixmap, QPen, QColor, QFont, QCursor
from PyQt5.QtCore import Qt, QRectF, pyqtSignal, QTimer

from core.kit_manager import KitManager


class PropertyDialog(QDialog):
    """
    元件属性输入对话框
    """
    def __init__(self, bom_data=None, used_designators=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("输入元件属性")
        self.setModal(True)
        self.setWindowFlags(Qt.Dialog | Qt.CustomizeWindowHint | Qt.WindowTitleHint | Qt.WindowCloseButtonHint)

        self.bom_data = bom_data or {"summary": [], "raw_designators": []}
        self.used_designators = used_designators if used_designators is not None else set()
        
        self.component_name = ""
        self.designator = None

        self.init_ui()

    def init_ui(self):
        layout = QFormLayout(self)

        self.name_combo = QComboBox()
        self.name_combo.setEditable(True)
        self.name_combo.setPlaceholderText("手动输入或下拉选择")
        for item in self.bom_data.get('summary', []):
            self.name_combo.addItem(item['component_name'])
        layout.addRow("元件名称:", self.name_combo)

        self.des_combo = QComboBox()
        self.des_combo.setEditable(True)
        self.des_combo.setPlaceholderText("手动输入或下拉选择位号")
        layout.addRow("绑定位号:", self.des_combo)

        self.name_combo.currentTextChanged.connect(self.on_name_changed)
        if self.name_combo.currentText():
            self.on_name_changed(self.name_combo.currentText())

        btn_box = QHBoxLayout()
        btn_ok = QPushButton("确认")
        btn_cancel = QPushButton("取消")
        btn_ok.clicked.connect(self.accept_data)
        btn_cancel.clicked.connect(self.reject)
        btn_box.addWidget(btn_ok)
        btn_box.addWidget(btn_cancel)
        layout.addRow(btn_box)

    def on_name_changed(self, text: str):
        """处理元件名称变更关联逻辑"""
        self.des_combo.clear()
        self.des_combo.addItem("")
        
        summary = self.bom_data.get('summary', [])
        matched_item = next((item for item in summary if item['component_name'] == text.strip()), None)
        
        if matched_item:
            available = [d for d in matched_item['designators'] if d not in self.used_designators]
            for d in available:
                self.des_combo.addItem(d, d)
        else:
            all_raw = self.bom_data.get('raw_designators', [])
            available_raw = [d for d in all_raw if d not in self.used_designators]
            for d in available_raw:
                self.des_combo.addItem(d, d)
                 
        if self.des_combo.count() > 1:
            self.des_combo.setCurrentIndex(1)

    def accept_data(self):
        """确认选择数据并关闭对话框。"""
        name = self.name_combo.currentText().strip()
        if not name:
            QMessageBox.warning(self, "警告", "元件名称不能为空！")
            return
            
        self.component_name = name
        des_text = self.des_combo.currentText().strip()
        self.designator = des_text if des_text else None
        self.accept()


class AnnotationScene(QGraphicsScene):
    """
    自绘标注场景层
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.drawing = False
        self.start_point = None
        self.current_rect_item = None
        self.main_ui = parent
        
        self.pen = QPen(QColor(255, 0, 0))
        self.pen.setWidth(2)
        self.pen.setCosmetic(True) 

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drawing = True
            self.start_point = event.scenePos()
            self.current_rect_item = QGraphicsRectItem()
            self.current_rect_item.setPen(self.pen)
            self.addItem(self.current_rect_item)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drawing and self.current_rect_item:
            end_point = event.scenePos()
            rect = QRectF(self.start_point, end_point).normalized()
            self.current_rect_item.setRect(rect)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.drawing:
            self.drawing = False
            end_point = event.scenePos()
            rect = QRectF(self.start_point, end_point).normalized()
            
            if rect.width() < 10 or rect.height() < 10:
                self.removeItem(self.current_rect_item)
                self.current_rect_item = None
                return

            success = self.main_ui.add_region_from_ui(rect)
            if not success:
                self.removeItem(self.current_rect_item)
            
            self.current_rect_item = None
        super().mouseReleaseEvent(event)


class InteractiveGraphicsView(QGraphicsView):
    """
    支持平移缩放的可交互视图类
    """
    def __init__(self, scene, parent=None):
        super().__init__(scene, parent)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorUnderMouse)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        
        self._is_panning = False
        self._pan_start_x = 0
        self._pan_start_y = 0
        
        self._current_scale = 1.0
        self._max_scale = 6.0 

    def wheelEvent(self, event):
        zoom_factor = 1.15
        
        view_rect = self.viewport().rect()
        scene_rect = self.sceneRect()
        if scene_rect.width() > 0 and scene_rect.height() > 0:
            scale_x = view_rect.width() / scene_rect.width()
            scale_y = view_rect.height() / scene_rect.height()
            min_scale = min(scale_x, scale_y) * 0.98
        else:
            min_scale = 0.1

        if event.angleDelta().y() > 0:
            next_scale = self._current_scale * zoom_factor
            if next_scale <= self._max_scale:
                self.scale(zoom_factor, zoom_factor)
                self._current_scale = next_scale
        else:
            next_scale = self._current_scale / zoom_factor
            if next_scale >= min_scale:
                self.scale(1.0 / zoom_factor, 1.0 / zoom_factor)
                self._current_scale = next_scale
            else:
                adjust_factor = min_scale / self._current_scale
                self.scale(adjust_factor, adjust_factor)
                self._current_scale = min_scale

    def mousePressEvent(self, event):
        if event.button() == Qt.MiddleButton:
            self._is_panning = True
            self._pan_start_x = event.x()
            self._pan_start_y = event.y()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._is_panning:
            dx = event.x() - self._pan_start_x
            dy = event.y() - self._pan_start_y
            self._pan_start_x = event.x()
            self._pan_start_y = event.y()
            
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - dx)
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - dy)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MiddleButton:
            self._is_panning = False
            self.setCursor(Qt.ArrowCursor)
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class AnnotationUI(QMainWindow):
    """
    负责元件规则区域标注的用户界面
    """
    saved_success = pyqtSignal()

    def __init__(self, kit_id: str):
        """
        初始化标注窗口

        Args:
            kit_id (str): 目标套件 ID
        """
        super().__init__()
        self.kit_id = kit_id
        self.kit_manager = KitManager()
        
        self.kit_config = {}
        self.annotations = []
        self.designators_list = []
        self.bom_data = {"summary": [], "raw_designators": []}

        self.load_core_data()
        self.init_ui()
        self.load_existing_annotations()

        QTimer.singleShot(150, self.show_opening_hint)

    def show_opening_hint(self):
        """显示初始操作提示信息"""
        msg_box = QMessageBox(self)
        msg_box.setWindowFlags(Qt.Dialog | Qt.CustomizeWindowHint | Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        msg_box.setWindowTitle("注意")
        msg_box.setText("请完成标注后记得点击保存")
        msg_box.setIcon(QMessageBox.Information) 
        msg_box.setStyleSheet("""
                QMessageBox #qt_msgbox_label { 
                    qproperty-alignment: AlignVCenter | AlignLeft;
                    padding-top: 5px;
                    padding-bottom: 0px;
                    padding-left: 0px; 
                    margin-left: -20px;
                    min-width: 300px; 
                    min-height: 30px; 
                }
            """)
        msg_box.setStandardButtons(QMessageBox.Ok)
        msg_box.exec_()

    def load_core_data(self):
        """加载与当前套件相关的所有核心数据"""
        try:
            self.kit_config = self.kit_manager.get_kit_config(self.kit_id)
            kit_dir = str(self.kit_manager.get_kit_path(self.kit_id))
            files = self.kit_config.get('files', {})
            
            rel_front_path = files.get('std_front')
            if not rel_front_path:
                raise ValueError("套件配置中未找到 正面标准图！")
            
            self.abs_front_path = os.path.normpath(os.path.join(kit_dir, rel_front_path))
            if not os.path.exists(self.abs_front_path):
                raise FileNotFoundError(f"找不到标准图文件: {self.abs_front_path}")

            rel_bom_path = files.get('bom')
            if rel_bom_path:
                abs_bom_path = os.path.normpath(os.path.join(kit_dir, rel_bom_path))
                from core.bom_parser import BOMParser
                self.bom_data = BOMParser.parse_bom(abs_bom_path)
                self.designators_list = self.bom_data.get('raw_designators', [])

        except Exception as e:
            QMessageBox.critical(self, "初始化失败", str(e))
            self.close()

    def init_ui(self):
        self.setWindowTitle(f"元件标注 - {self.kit_id}")
        self.resize(1024, 768)

        toolbar = QToolBar("Main")
        self.addToolBar(toolbar)

        btn_save = QPushButton("💾 保存标注至套件")
        btn_save.clicked.connect(self.save_to_kit)
        toolbar.addWidget(btn_save)

        self.scene = AnnotationScene(self)
        self.view = InteractiveGraphicsView(self.scene, self)
        
        pixmap = QPixmap(self.abs_front_path)
        self.scene.addPixmap(pixmap)
        self.scene.setSceneRect(0, 0, pixmap.width(), pixmap.height())

        self.setCentralWidget(self.view)

    def load_existing_annotations(self):
        """提取并渲染现有的组件区域标注信息"""
        rules = self.kit_config.get('rules', {})
        components = rules.get('components', [])
        
        comp_pen = QPen(QColor(0, 255, 0), 2)
        comp_pen.setCosmetic(True)

        for comp in components:
            self.annotations.append(comp)
            
            rect = QRectF(comp['x'], comp['y'], comp['w'], comp['h'])
            rect_item = QGraphicsRectItem(rect)
            rect_item.setPen(comp_pen)
            self.scene.addItem(rect_item)
            
            label = comp.get('designator') or comp.get('component_name')
            text_item = QGraphicsTextItem(label)
            font = QFont()
            font.setPointSize(33)       
            font.setBold(True)          
            text_item.setFont(font)
            text_item.setDefaultTextColor(QColor(255, 255, 0))
            text_item.setPos(rect.x(), rect.y() - 55)
            self.scene.addItem(text_item)

    def add_region_from_ui(self, rect: QRectF) -> bool:
        """
        拦截自场景产生的交互式标注请求

        Args:
            rect (QRectF): 框选范围

        Returns:
            bool: 是否确认添加该区域
        """
        used_des = set()
        for comp in self.annotations:
            if comp.get('designator'):
                used_des.add(comp['designator'])

        dialog = PropertyDialog(bom_data=self.bom_data, used_designators=used_des, parent=self)
        
        if dialog.exec_() == QDialog.Accepted:
            region_data = {
                "region_id": f"reg_{uuid.uuid4().hex[:8]}",
                "x": int(rect.x()),
                "y": int(rect.y()),
                "w": int(rect.width()),
                "h": int(rect.height()),
                "component_name": dialog.component_name,
                "designator": dialog.designator,
                "side": "front"
            }
            self.annotations.append(region_data)

            display_label = dialog.designator if dialog.designator else dialog.component_name
            text_item = QGraphicsTextItem(display_label)
            font = QFont()
            font.setPointSize(33)       
            font.setBold(True)          
            text_item.setFont(font)
            text_item.setDefaultTextColor(QColor(255, 255, 0))
            text_item.setPos(rect.x(), rect.y() - 55)
            self.scene.addItem(text_item)
            
            return True
        return False

    def save_to_kit(self):
        """将生成的规则集持久化到套件配置中"""
        try:
            if 'rules' not in self.kit_config:
                self.kit_config['rules'] = {}
            self.kit_config['rules']['components'] = self.annotations
            
            if self.kit_config.get('status') == 'draft':
                self.kit_config['status'] = 'annotating'

            self.kit_manager.update_kit(self.kit_id, self.kit_config)
            self.saved_success.emit()
            
            msg = QMessageBox(self)
            msg.setWindowFlags(Qt.Dialog | Qt.CustomizeWindowHint | Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
            msg.setWindowTitle("提示")
            msg.setText(f"已将 {len(self.annotations)} 条元件标注成功保存！")
            msg.setContentsMargins(0, 0, 0, 0)
            msg.setStyleSheet("""
                QLabel { 
                    qproperty-alignment: AlignLeft;
                    padding-top: 5px;
                    padding-bottom: 0px;
                    padding-left: 0px; 
                    margin-left: -20px;
                    min-width: 270px; 
                    min-height: 30px; 
                }
            """)
            msg.setStandardButtons(QMessageBox.Ok)
            msg.exec_()
            
        except Exception as e:
            QMessageBox.critical(self, "保存失败", f"写入 JSON 失败: {str(e)}")