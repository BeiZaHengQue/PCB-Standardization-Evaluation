import cv2
import json
import uuid
import numpy as np
from datetime import datetime
from pathlib import Path
import logging
from typing import Dict
from utils.path_manager import PathManager

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

class ReportGenerator:
    """
    负责构建与输出分析报告
    """
    def __init__(self):
        """
        初始化报告生成器
        """
        self.reports_dir = PathManager.get_user_data_path("reports")
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    def build_report_data(self, student_info: Dict, kit_config: Dict, score_result: Dict, vis_img: np.ndarray) -> Dict:
        """
        构建结构化的报告数据字典并保存可视化结果图

        Args:
            student_info (Dict): 学生基本信息
            kit_config (Dict): 套件配置项
            score_result (Dict): 评分引擎输出结果
            vis_img (np.ndarray): 包含识别框的可视化分析图

        Returns:
            Dict: 序列化后的报告数据内容
        """
        report_id = f"rep_{uuid.uuid4().hex[:12]}"
        
        vis_image_name = f"{report_id}_annotated.jpg"
        vis_image_path = self.reports_dir.joinpath(vis_image_name)
        PathManager.cv_imwrite(str(vis_image_path), vis_img)
        stats = score_result.get('stats', {})
        failed_count = stats.get('EMPTY', 0) + stats.get('PARTIAL', 0) + stats.get('PRESENT_BAD', 0)

        return {
            "report_id": report_id,
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "student": student_info,
            "kit_name": kit_config.get("kit_name", "未知套件"),
            "total_score": score_result["overall"]["total_score"],
            "stats": stats,
            "failed_count": failed_count,
            "annotated_image_path": str(vis_image_path),
            "annotated_image_name": vis_image_name,
            "anomalies": [item for item in score_result["details"] if item.get('state') != 'PRESENT_OK']
        }

    def export_to_json(self, report_data: Dict) -> Path:
        """
        将报告数据导出为 JSON 格式

        Args:
            report_data (Dict): 构建好的报告数据字典

        Returns:
            Path: 生成的 JSON 文件路径
        """
        file_path = self.reports_dir.joinpath(f"{report_data['report_id']}.json")
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(report_data, f, indent=4, ensure_ascii=False)
        return file_path

    def export_to_html(self, report_data: Dict) -> Path:
        """
        生成可视化 HTML 报告

        Args:
            report_data (Dict): 构建好的报告数据字典

        Returns:
            Path: 生成的 HTML 文件路径
        """
        file_path = self.reports_dir.joinpath(f"{report_data['report_id']}.html")
        
        anomalies_rows = ""
        for item in report_data['anomalies']:
            label = item.get('designator') or item.get('component_name')
            anomalies_rows += f"""
            <tr>
                <td style='font-weight:bold;'>{label}</td>
                <td><span style='color:white; background-color:#e74c3c; padding:2px 6px; border-radius:3px;'>{item['state']}</span></td>
                <td>{item.get('reason', '')}</td>
            </tr>
            """
            
        if not anomalies_rows:
            anomalies_rows = "<tr><td colspan='4' style='color:green; text-align:center;'>🎉 未检测到任何异常。</td></tr>"

        html_content = f"""
        <!DOCTYPE html>
        <html lang="zh-CN">
        <head>
            <meta charset="UTF-8">
            <title>检测评估结果 - {report_data['student']['name']}</title>
            <style>
                body {{ font-family: sans-serif; background-color: #f4f6f9; color: #333; max-width: 900px; margin: 0 auto; padding: 20px; }}
                .container {{ background: #fff; padding: 20px; border-radius: 8px; box-shadow: 0 2px 10px rgba(0,0,0,0.1); }}
                .header-flex {{ display: flex; justify-content: space-between; border-bottom: 2px solid #2c3e50; padding-bottom: 10px; margin-bottom: 20px; }}
                .score-box {{ text-align: right; }}
                .score {{ font-size: 32px; color: #e74c3c; font-weight: bold; }}
                .visual-section {{ text-align: center; margin: 20px 0; background: #222; padding: 10px; border-radius: 4px; }}
                .visual-section img {{ max-width: 100%; height: auto; border: 2px solid #555; }}
                .visual-hint {{ color: #ccc; font-size: 14px; margin-top: 8px; }}
                table {{ width: 100%; border-collapse: collapse; margin-top: 15px; font-size: 14px; }}
                th, td {{ border: 1px solid #ddd; padding: 10px; text-align: left; }}
                th {{ background-color: #f8f9fa; }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header-flex">
                    <div>
                        <h2 style="margin:0;">装配实训智能评估报告</h2>
                        <p style="margin:5px 0 0 0; color:#666;">姓名: {report_data['student'].get('name')}  | 学号: {report_data['student'].get('student_id')}  |  套件: {report_data['kit_name']}</p>
                    </div>
                    <div class="score-box">
                        <div style="font-size:14px; color:#666;">系统评估得分</div>
                        <div class="score">{report_data['total_score']}</div>
                    </div>
                </div>

                <div class="visual-section">
                    <img src="{report_data['annotated_image_name']}" alt="带框检测图">
                    <div class="visual-hint">🟢 正常 (Normal) &nbsp;&nbsp;&nbsp; 🔴 异常 (EMPTY / PARTIAL / BAD) &nbsp;&nbsp;&nbsp; 🟡 待核验 (UNKNOWN)</div>
                </div>

                <h3>检测到的异常项 ({report_data['failed_count']}处)</h3>
                <table>
                    <thead><tr><th>元件</th><th>系统判定状态</th><th>简短说明</th></tr></thead>
                    <tbody>{anomalies_rows}</tbody>
                </table>
            </div>
        </body>
        </html>
        """
        
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(html_content)
        return file_path