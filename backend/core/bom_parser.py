import csv
import logging
import re
from pathlib import Path
from typing import Dict, List, Any

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

class BOMParser:
    """
    BOM 解析器
    """
    
    @staticmethod
    def _natural_sort_key(s: str) -> List[Any]:
        """
        生成自然排序键，用于正确比较包含数字的字符串

        Arge:
            s (str): 待排序的字符串

        Returns:
            List[Any]: 拆分后的排序键列表
        """
        return [int(text) if text.isdigit() else text.lower() for text in re.split(r'(\d+)', s)]

    @staticmethod
    def _expand_designators(raw_text: str) -> List[str]:
        """
        解析并展开连续的位号文本（如 R1-R3 展开为 R1, R2, R3）

        Args:
            raw_text (str): 原始位号字符串

        Returns:
            List[str]: 展开后的位号列表
        """
        if not raw_text:
            return []
        
        tokens = [t.strip() for t in re.split(r'[,;；，\s]+', raw_text) if t.strip()]
        expanded = []
        
        for token in tokens:
            match = re.match(r'^([A-Za-z]+)(\d+)-([A-Za-z]*)(\d+)$', token)
            if match:
                prefix1, start_num, prefix2, end_num = match.groups()
                prefix = prefix1 if not prefix2 else prefix2
                
                start = int(start_num)
                end = int(end_num)
                
                if start <= end:
                    for i in range(start, end + 1):
                        expanded.append(f"{prefix}{i}")
                else:
                    expanded.append(token)
            else:
                expanded.append(token)
                
        return expanded

    @staticmethod
    def parse_bom(bom_path: str) -> Dict[str, Any]:
        """
        读取并解析 BOM 文件

        Args:
            bom_path (str): BOM 文件路径

        Returns:
            Dict[str, Any]: 包含元件信息的字典
        """
        result = {"summary": [], "raw_designators": []}
        if not bom_path or not Path(bom_path).exists():
            return result

        try:
            with open(bom_path, 'r', encoding='utf-8-sig') as f:
                content = f.read()
                delimiter = '\t' if '\t' in content and content.count('\t') > content.count(',') else ','
                f.seek(0)
                
                reader = csv.DictReader(f, delimiter=delimiter)
                if not reader.fieldnames:
                    return result
                
                des_key = next((k for k in ['Designator','位置', '位号', 'RefDes', 'Reference', '器件位号'] if k in reader.fieldnames), None)
                name_key = next((k for k in ['Comment','元件名称', '名称', '型号', 'Value', 'Part Type', '规格', 'Description'] if k in reader.fieldnames), None)

                if not des_key:
                    des_key = reader.fieldnames[0]
                    name_key = reader.fieldnames[1] if len(reader.fieldnames) > 1 else None

                comp_map = {}
                all_raw = []

                for row in reader:
                    des_val = row.get(des_key, "").strip()
                    name_val = row.get(name_key, "").strip() if name_key else "未知元件"
                    if not name_val:
                        name_val = "未知元件"

                    if des_val:
                        tokens_expanded = BOMParser._expand_designators(des_val)
                        if tokens_expanded:
                            if name_val not in comp_map:
                                comp_map[name_val] = []
                            comp_map[name_val].extend(tokens_expanded)
                            all_raw.extend(tokens_expanded)

                for name, des_list in comp_map.items():
                    clean_des = sorted(list(set(des_list)), key=BOMParser._natural_sort_key)
                    result["summary"].append({
                        "component_name": name,
                        "quantity": len(clean_des),
                        "designators": clean_des
                    })
                
                result["raw_designators"] = sorted(list(set(all_raw)), key=BOMParser._natural_sort_key)

        except Exception as e:
            logging.error(f"BOM解析异常: {e}")

        return result

    @staticmethod
    def format_summary_for_display(summary_list: List[Dict]) -> str:
        """
        格式化 BOM 摘要用于 UI 显示

        Args:
            summary_list (List[Dict]): 解析后的元件摘要列表

        Returns:
            str: 格式化后的多行文本
        """
        if not summary_list:
            return "暂无有效BOM解析数据"
        
        lines = []
        for item in summary_list:
            name = item.get('component_name', '未知')
            qty = item.get('quantity', 0)
            des_list = item.get('designators', [])
            
            if len(des_list) >= 3:
                des_str = f"{des_list[0]} ... {des_list[-1]}"
            else:
                des_str = ", ".join(des_list)
                
            lines.append(f"{name} ×{qty} 位号：{des_str}")
            
        return "\n".join(lines)