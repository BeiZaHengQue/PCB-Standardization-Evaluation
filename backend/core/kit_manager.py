import json
import uuid
import shutil
import zipfile
from datetime import datetime
from typing import Dict, List, Optional, Tuple
import logging
from pathlib import Path

from utils.path_manager import PathManager

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

class KitManager:
    """
    教学套件管理器。
    """

    FILE_ROLES = ['blank_front', 'blank_back', 'std_front', 'std_back', 'bom']

    def __init__(self):
        self.kits_dir = PathManager.get_kits_dir()
        self.active_kit_id: Optional[str] = None

    def _get_kit_path(self, kit_id: str) -> Path:
        """
        获取指定套件的内部物理目录

        Args:
            kit_id (str): 套件唯一标识

        Returns:
            Path: 套件目录路径
        """
        return self.kits_dir.joinpath(f"kit_{kit_id}")    

    def get_kit_path(self, kit_id: str) -> Path:
        """
        获取指定套件的物理目录

        Args:
            kit_id (str): 套件唯一标识

        Returns:
            Path: 套件目录路径
        """
        return self._get_kit_path(kit_id)

    def create_kit(self, kit_name: str, kit_type: str = "standard", capabilities: dict = None, description: str = "") -> str:
        """
        创建新套件并初始化物理目录结构。

        Args:
            kit_name (str): 套件名称
            kit_type (str): 套件类型
            capabilities (dict, optional): 套件能力配置
            description (str, optional): 套件描述

        Returns:
            str: 新建套件的 ID
        """
        kit_id = str(uuid.uuid4())
        
        if capabilities is None:
            capabilities = {"has_std_front": True, "has_std_back": False}
            
        kit_dir = self._get_kit_path(kit_id)
        kit_dir.mkdir(parents=True, exist_ok=True)
        kit_dir.joinpath("images").mkdir(exist_ok=True)

        solder_weight = 0.3 if capabilities.get('has_std_back', False) else 0.0
        
        config = {
            "kit_id": kit_id,
            "kit_name": kit_name,
            "kit_type": kit_type,
            "status": "draft",      
            "description": description,
            "created_at": datetime.now().isoformat(),
            "updated_at": datetime.now().isoformat(),
            "capabilities": capabilities,
            "files": { role: None for role in self.FILE_ROLES },
            "scoring_weights": {
                "assembly_correctness": 0.4 if solder_weight > 0 else 0.6,
                "direction_correctness": 0.2 if solder_weight > 0 else 0.3,
                "solder_quality": solder_weight,
                "cleanliness": 0.1
            },
            "rules": {
                "components": [],       
                "solder_regions": []
            }
        }
        
        self._save_config(kit_id, config)
        logging.info(f"成功创建套件: {kit_name} [{kit_type}], 状态: draft")
        return kit_id

    def list_kits(self) -> List[Dict]:
        """
        列出库中所有套件的摘要信息

        Returns:
            List[Dict]: 包含各套件简要信息的列表
        """
        kits = []
        for kit_folder in self.kits_dir.iterdir():
            if kit_folder.is_dir() and kit_folder.name.startswith("kit_"):
                kit_id = kit_folder.name.replace("kit_", "")
                config = self._load_config(kit_id)
                if config:
                    kits.append({
                        "kit_id": config.get("kit_id"),
                        "kit_name": config.get("kit_name"),
                        "kit_type": config.get("kit_type"),
                        "status": config.get("status"),
                        "created_at": config.get("created_at")
                    })
        return sorted(kits, key=lambda x: x['created_at'] or "", reverse=True)

    def import_kit_file(self, kit_id: str, source_file_path: str, file_role: str) -> bool:
        """
        导入外部文件到指定套件。

        Args:
            kit_id (str): 套件唯一标识
            source_file_path (str): 外部文件绝对路径
            file_role (str): 文件角色（定义见 FILE_ROLES）

        Returns:
            bool: 导入成功与否
        """
        source_path = Path(source_file_path)
        if not source_path.exists():
            raise FileNotFoundError(f"源文件不存在: {source_path}")

        config = self._load_config(kit_id)
        if not config:
            raise ValueError(f"套件 {kit_id} 不存在")
            
        cap_key = f"has_{file_role}"
        if not config.get('capabilities', {}).get(cap_key, False):
            raise ValueError(f"当前套件配置 ({config['kit_type']}) 不需要文件: {file_role}")

        kit_dir = self._get_kit_path(kit_id)
        ext = source_path.suffix.lower()
        
        if file_role == 'bom':
            target_filename = f"bom_{kit_id[:8]}{ext}"
            target_path = kit_dir.joinpath(target_filename)
            rel_path = target_filename
        else:
            target_filename = f"{file_role}{ext}"
            target_path = kit_dir.joinpath("images", target_filename)
            rel_path = f"images/{target_filename}"

        shutil.copy2(source_path, target_path)
        config['files'][file_role] = rel_path
        
        self._update_status_after_file_change(config, kit_dir)
        self._save_config(kit_id, config)
        logging.info(f"成功导入 {file_role}。当前状态: {config['status']}")
        return True

    def _update_status_after_file_change(self, config: Dict, kit_dir: Path):
        """
        更新套件状态

        Args:
            config (Dict): 当前套件配置
            kit_dir (Path): 套件目录路径
        """
        if config['status'] != 'draft':
            return 

        caps = config['capabilities']
        is_complete = True
        
        for role in self.FILE_ROLES:
            cap_key = f"has_{role}"
            if caps.get(cap_key, False):
                rel_path = config['files'].get(role)
                if not rel_path or not kit_dir.joinpath(rel_path).exists():
                    is_complete = False
                    break
                    
        if is_complete:
            config['status'] = 'annotating'
            logging.info(f"套件 {config['kit_id']} 资料已齐，状态转为: annotating")

    def publish_kit(self, kit_id: str):
        """
        将套件状态发布为 ready

        Args:
            kit_id (str): 套件唯一标识
        """
        config = self._load_config(kit_id)
        if config['status'] == 'draft':
            raise RuntimeError("套件资料未齐，无法转换为 ready 状态。")
            
        config['status'] = 'ready'
        config['updated_at'] = datetime.now().isoformat()
        self._save_config(kit_id, config)
        logging.info(f"套件 {kit_id} 转换为 ready 状态")

    def load_kit(self, kit_id: str) -> Dict:
        """
        加载并激活套件（仅支持 ready 状态）

        Args:
            kit_id (str): 套件唯一标识

        Returns:
            Dict: 套件完整配置。
        """
        config = self._load_config(kit_id)
        if not config:
            raise ValueError("套件不存在")
            
        if config['status'] != 'ready':
            raise RuntimeError(f"套件不满足检测条件。当前状态为: {config['status']}")
            
        self.active_kit_id = kit_id
        logging.info(f"套件 {kit_id} 加载成功。")
        return config

    def delete_kit(self, kit_id: str):
        """
        彻底删除套件资源及配置。

        Args:
            kit_id (str): 套件唯一标识
        """
        kit_dir = Path(self._get_kit_path(kit_id))
        if kit_dir.exists():
            shutil.rmtree(kit_dir)
            if self.active_kit_id == kit_id:
                self.active_kit_id = None
            logging.info(f"套件 {kit_id} 已删除")

    def export_kit_to_zip(self, kit_id: str, export_path: str) -> str:
        """
        将套件导出为 ZIP 压缩包

        Args:
            kit_id (str): 套件唯一标识。
            export_path (str): 导出存放路径

        Returns:
            str: 生成的 ZIP 文件绝对路径
        """
        kit_dir = Path(self._get_kit_path(kit_id))
        if not kit_dir.exists():
            raise FileNotFoundError(f"套件目录不存在: {kit_dir}")
            
        config = self._load_config(kit_id)
        kit_name = config.get("kit_name", kit_id)
        export_dir = Path(export_path)
        zip_filename = export_dir / f"{kit_name}_export.zip"
     
        with zipfile.ZipFile(zip_filename, 'w', zipfile.ZIP_DEFLATED) as zipf:
            for file_path in kit_dir.rglob('*'):
                if file_path.is_file():
                    arcname = file_path.relative_to(kit_dir)
                    zipf.write(file_path, arcname)
         
        return str(zip_filename)

    def _save_config(self, kit_id: str, config: Dict):
        """保存套件配置至磁盘"""
        config_path = self._get_kit_path(kit_id).joinpath("kit_config.json")
        with open(config_path, 'w', encoding='utf-8') as f:
            json.dump(config, f, indent=4, ensure_ascii=False)

    def _load_config(self, kit_id: str) -> Optional[Dict]:
        """从磁盘加载套件配置"""
        config_path = self._get_kit_path(kit_id).joinpath("kit_config.json")
        if not config_path.exists():
            return None
        with open(config_path, 'r', encoding='utf-8') as f:
            return json.load(f)
        
    def get_kit_config(self, kit_id: str) -> Optional[Dict]:
        """
        获取当前套件配置。

        Args:
            kit_id (str): 套件唯一标识

        Returns:
            Optional[Dict]: 套件配置字典或 None
        """
        return self._load_config(kit_id)

    def update_kit(self, kit_id: str, config: Dict):
        """
        更新套件配置。

        Args:
            kit_id (str): 套件唯一标识
            config (Dict): 新的配置数据
        """
        self._save_config(kit_id, config)