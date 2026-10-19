import cv2
import numpy as np
import logging
from typing import Dict, List, Tuple, Optional

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

class RegionEvaluator:
    """
    图像区域特征评估器，执行基于模板的装配状态检测
    """

    def __init__(self, 
                 th_ok: float = 0.65, 
                 th_partial: float = 0.45, 
                 th_blank: float = 0.65, 
                 margin: float = 0.10,
                 low_conf_threshold: float = 0.30,
                 edge_empty_threshold: float = 0.05,
                 enable_smart_enhance: bool = True):
        """
        初始化评估参数

        Args:
            th_ok (float): 判定为正常的置信度阈值
            th_partial (float): 判定为偏离/不完整的置信度阈值
            th_blank (float): 判定为空位的置信度阈值
            margin (float): 对比时的显著差异安全边距
            low_conf_threshold (float): 极低置信度拦截阈值
            edge_empty_threshold (float): 空位边缘密度阈值
            enable_smart_enhance (bool): 是否启用局部图像增强
        """
        self.th_ok = th_ok
        self.th_partial = th_partial
        self.th_blank = th_blank
        self.margin = margin
        self.low_conf_threshold = low_conf_threshold
        self.edge_empty_threshold = edge_empty_threshold
        self.enable_smart_enhance = enable_smart_enhance

    def _get_gray(self, img: np.ndarray) -> np.ndarray:
        """
        转换图像为灰度格式
        """
        if img is None or img.size == 0:
            return img
        if len(img.shape) == 3:
            return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        return img.copy()

    def _smart_enhance_roi(self, roi_gray: np.ndarray) -> np.ndarray:
        """
        智能增强局部关注区域的对比度
        """
        if not self.enable_smart_enhance or roi_gray is None or roi_gray.size == 0:
            return roi_gray

        contrast = np.std(roi_gray)

        if contrast < 35.0:
            clahe = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(4, 4))
            return clahe.apply(roi_gray)

        return roi_gray

    def evaluate(self, 
                 std_img: np.ndarray, 
                 aligned_img: np.ndarray, 
                 rules: Dict, 
                 blank_img: Optional[np.ndarray] = None) -> Tuple[List[Dict], np.ndarray]:
        """
        执行区域检测及状态分类
        """
        if std_img.shape[:2] != aligned_img.shape[:2]:
            raise ValueError(f"输入图像尺寸不一致！std: {std_img.shape[:2]}, aligned: {aligned_img.shape[:2]}")

        results = []
        vis_img = aligned_img.copy()
        
        components = rules.get("components", [])
        if not components:
            logging.warning("规则中未包含元件区域配置。")
            return results, vis_img

        std_gray = self._get_gray(std_img)
        test_gray = self._get_gray(aligned_img)
        blank_gray = self._get_gray(blank_img) if blank_img is not None else None

        img_h, img_w = std_gray.shape

        for comp in components:
            x, y, w, h = comp['x'], comp['y'], comp['w'], comp['h']
            name = comp.get('component_name', '未知')
            designator = comp.get('designator', '')
            label_name = designator if designator else name
            
            if x < 0 or y < 0 or x + w > img_w or y + h > img_h:
                logging.warning(f"区域 {label_name} 坐标越界，跳过评估。")
                continue

            sim_std = 0.0
            sim_blank = 0.0
            edge_density = 0.0
            sim_std_fwd = 0.0
            sim_std_rev = 0.0
            
            # 提取并增强模板与搜寻区域
            tmpl_std = self._smart_enhance_roi(std_gray[y:y+h, x:x+w])
            tmpl_blank = None
            if blank_gray is not None:
                tmpl_blank = self._smart_enhance_roi(blank_gray[y:y+h, x:x+w])

            padding = max(10, min(w // 3, h // 3))
            s_x1, s_y1 = max(0, x - padding), max(0, y - padding)
            s_x2, s_y2 = min(img_w, x + w + padding), min(img_h, y + h + padding)
            
            search_area = self._smart_enhance_roi(test_gray[s_y1:s_y2, s_x1:s_x2])

            # 匹配检测图
            # cv2.imwrite(
            #     f"F:\HengQue\zhuomian\kechuangziliao\pictures\mobanpipei/{label_name} tmpl.jpg",
            #     tmpl_std
            # )
            
            # cv2.imwrite(
            #     f"F:\HengQue\zhuomian\kechuangziliao\pictures\mobanpipei/{label_name} search.jpg",
            #     search_area
            # )

            # 计算边缘密度
            sh_h, sh_w = search_area.shape[:2]
            if sh_h > 0 and sh_w > 0:
                edges = cv2.Canny(search_area, 50, 150)
                edge_density = np.sum(edges > 0) / (sh_h * sh_w)

            # 模板匹配计算
            # 标准模板匹配
            if tmpl_std.shape[0] <= sh_h and tmpl_std.shape[1] <= sh_w:
                res_std = cv2.matchTemplate(search_area, tmpl_std, cv2.TM_CCOEFF_NORMED)
                _, sim_std_fwd, _, _ = cv2.minMaxLoc(res_std)
                sim_std = sim_std_fwd

            # 色环电阻反向匹配
            is_resistor = "电阻" in name or "resistor" in name.lower()
            if is_resistor and tmpl_std.shape[0] <= sh_h and tmpl_std.shape[1] <= sh_w:
                tmpl_std_rev = cv2.rotate(tmpl_std, cv2.ROTATE_180)
                res_rev = cv2.matchTemplate(search_area, tmpl_std_rev, cv2.TM_CCOEFF_NORMED)
                _, sim_std_rev, _, _ = cv2.minMaxLoc(res_rev)
                # 电阻的基准相似度取正反最大值，供外层判断是否有元件
                sim_std = max(sim_std_fwd, sim_std_rev)

            # 空板模板匹配
            if tmpl_blank is not None and tmpl_blank.shape[0] <= sh_h and tmpl_blank.shape[1] <= sh_w:
                res_blank = cv2.matchTemplate(search_area, tmpl_blank, cv2.TM_CCOEFF_NORMED)
                _, sim_blank, _, _ = cv2.minMaxLoc(res_blank)

            # 状态机流转初始化
            state = "UNKNOWN"
            reason = ""
            confidence = float(max(sim_std, sim_blank))

            # 第一层：置信度拦截
            if confidence < self.low_conf_threshold:
                if edge_density < self.edge_empty_threshold:
                    state = "EMPTY"
                    reason = "疑似缺失"
                else:
                    state = "UNKNOWN"
                    reason = "无法判断，需人工核验"
                    
            # 第二层：双基准/单基准常态流转
            else:
                if blank_gray is not None:
                    # 双基准
                    if sim_std >= self.th_ok and sim_std > sim_blank + self.margin:
                        state = "PRESENT_OK"
                        reason = "装配正确"
                    elif sim_blank >= self.th_blank and sim_blank > sim_std + self.margin:
                        state = "EMPTY"
                        confidence = float(sim_blank)
                        reason = "疑似为元件缺失"
                    elif self.th_partial <= sim_std < self.th_ok and (sim_std - sim_blank) > self.margin:
                        state = "PARTIAL"
                        reason = "装配不完整或严重偏移"
                    else:
                        if edge_density < self.edge_empty_threshold:
                            state = "EMPTY"
                            reason = "疑似为元件缺失"
                        else:
                            state = "PRESENT_BAD"
                            reason = "错误装配"
                else:
                    # 单基准
                    if sim_std >= self.th_ok:
                        state = "PRESENT_OK"
                        reason = "贴装正确"
                    elif self.th_partial <= sim_std < self.th_ok:
                        state = "PARTIAL"
                        reason = "装配不完整或偏移"
                    else:
                        if edge_density < self.edge_empty_threshold:
                            state = "EMPTY"
                            reason = "疑似装错元件"
                        else:
                            state = "PRESENT_BAD"
                            reason = "疑似缺件"

                # # 第三层：色环电阻独立覆盖
                # if is_resistor and state not in ["EMPTY", "UNKNOWN"]:
                #     if sim_std_fwd > sim_std_rev + self.margin:
                #         state = "PRESENT_OK"
                #         reason = "色装配正确"
                #     elif sim_std_rev > sim_std_fwd + self.margin:
                #         state = "PRESENT_BAD"
                #         reason = "疑似方向不一致"
                #     else:
                #          state = "UNKNOWN"
                #          reason = "无法判断，待审核"

            logging.info(
                f"[评估日志] region_id={comp.get('region_id', 'N/A')} | designator={designator} | component={name} | "
                f"state={state} | confidence={confidence:.3f} | sim_std={sim_std:.3f} "
                f"| sim_blank={sim_blank:.3f} | edge_density={edge_density:.3f}"
            )
            if is_resistor:
                logging.info(f" 电阻方向: 正向(fwd)={sim_std_fwd:.3f}, 反向(rev)={sim_std_rev:.3f}")

            result_item = {
                "region_id": comp.get("region_id"),
                "component_name": name,
                "designator": designator,
                "box_coords": {"x": x, "y": y, "w": w, "h": h},
                "state": state,
                "confidence": confidence,
                "reason": reason
            }
            results.append(result_item)

            draw_box = False
            draw_text = False
            
            if state in ["EMPTY", "PARTIAL", "PRESENT_BAD", "UNKNOWN"]:
                draw_box = True
                draw_text = True
                
                if state == "UNKNOWN":
                    box_color = (0, 255, 255)
                    text_prefix = "[UNKNOWN]"
                else:
                    box_color = (0, 0, 255)
                    text_prefix = f"[{'BAD' if state=='PRESENT_BAD' else state}]"

            if draw_box:
                cv2.rectangle(
                    vis_img,
                    (x, y),
                    (x+w, y+h),
                    box_color,
                    8
                )
            
            if draw_text:
                label = f"{text_prefix} {label_name}"
                text_y = y - 8 if y - 8 > 15 else y + h + 20
                cv2.putText(vis_img, label, (x, text_y), cv2.FONT_HERSHEY_SIMPLEX, 1, box_color, 3)

        return results, vis_img