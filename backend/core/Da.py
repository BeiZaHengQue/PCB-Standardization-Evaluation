from bom_parser import BOMParser
import os
from pathlib import Path
import json
# 动态数据存储 + 格式兼容
# address目录名
# 输出文件
# 格式处理
class DataLoadError(RuntimeError):
    pass
def Data_storage(address: str = "bom_parsed", Naming: str = ""
                 ,root: str = ".", File_extension: str = ".json"):
    address = Path(root) / address / Naming / File_extension
    try:
        with address.open("w", encoding = "utf-8") as f:
            return json.load(f)
    except FileNotFoundError as e:
        raise DataLoadError(f"File not found: {address}") from e
    except json.JSONDecodeError as e:
        raise DataLoadError(f"Invalid JSON: {address}: {e}") from e
    except OSError as e:
        raise DataLoadError(f"Cannot read: {address}: {e}")
    def write_csv():
        pass
    def write_txt():
        pass
    def write_json():
        pass
    def write_mp4():
        pass
    def write_html():
        pass
Data_storage(Naming = "ui")