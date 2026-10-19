import logging
from typing import Dict, List

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

class ScoringEngine:
    """
    负责基于组件评估状态计算装配总分
    """
    
    SCORE_MAP = {
        "PRESENT_OK": 100.0,
        "PARTIAL": 50.0,
        "UNKNOWN": 80.0,
        "EMPTY": 10.0,      
        "PRESENT_BAD": 0.0  
    }

    def calculate_scores(self, kit_config: Dict, eval_results: List[Dict]) -> Dict:
        """
        计算装配评估分数

        Args:
            kit_config (Dict): 当前使用的套件配置数据
            eval_results (List[Dict]): 视觉引擎输出的区域评估结果

        Returns:
            Dict: 包含统计信息及最终分数的字典

        Raises:
            ValueError: 若传入评估结果为空
        """
        if not eval_results:
            raise ValueError("未包含任何评估结果对象，无法计算得分。")

        total_items = len(eval_results)
        
        state_counts = {"PRESENT_OK": 0, "EMPTY": 0, "PARTIAL": 0, "PRESENT_BAD": 0, "UNKNOWN": 0}
        total_raw_score = 0.0
        
        for r in eval_results:
            state = r.get('state', 'UNKNOWN')
            state_counts[state] = state_counts.get(state, 0) + 1
            total_raw_score += self.SCORE_MAP.get(state, 50.0)

        final_score = total_raw_score / total_items
        
        max_score_limit = 98.0
        is_flawless = (total_raw_score / total_items) >= 100.0

        if final_score > max_score_limit:
            final_score = max_score_limit

        return {
            "overall": {
                "total_score": round(final_score, 1),
                "is_perfect": is_flawless
            },
            "stats": state_counts,
            "details": eval_results
        }