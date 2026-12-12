# 向量检索测试数据集

**版本：** v1.0  
**日期：** 2026-03-29  
**测试阶段：** 第一阶段 - 文档处理与向量化  

---

## 测试Query清单（10个）

| 编号 | Query | 预期相关文档类型 | 难易度 | 相关性目标 |
|------|-------|-----------------|--------|-----------|
| Q01 | 人工智能在金融领域的应用 | AI+金融相关文档 | 简单 | ≥80% |
| Q02 | 机器学习模型训练步骤 | 技术方法类文档 | 简单 | ≥80% |
| Q03 | 如何使用Python进行数据分析 | Python+数据处理文档 | 中等 | ≥80% |
| Q04 | 深度学习反向传播算法原理 | 算法理论类文档 | 中等 | ≥80% |
| Q05 | 自然语言处理关键技术 | NLP相关文档 | 简单 | ≥80% |
| Q06 | 大数据架构设计原则 | 系统架构类文档 | 中等 | ≥80% |
| Q07 | 云计算资源调度方法 | 云技术相关文档 | 中等 | ≥80% |
| Q08 | 区块链共识机制比较 | 区块链技术文档 | 较难 | ≥70% |
| Q09 | 量化投资策略回测方法 | 金融量化文档 | 较难 | ≥70% |
| Q10 | 企业数字化转型路径 | 数字化转型文档 | 较难 | ≥70% |

---

## 相关性标注说明

### 标注方法

对每个Query返回的Top-10结果，逐条进行相关性标注：

| 标签 | 含义 | 权重 |
|------|------|------|
| **RR**（完全相关） | 答案直接存在于该文档 | 1.0 |
| **PR**（部分相关） | 文档包含部分相关信息 | 0.5 |
| **NR**（不相关） | 文档与Query无关 | 0.0 |

### 得分计算

```
相关性得分 = Σ(各结果权重) / N × 100%

示例：
Q01返回Top-10，人工标注：[RR, RR, PR, NR, RR, PR, NR, RR, PR, NR]
得分 = (1.0+1.0+0.5+0.0+1.0+0.5+0.0+1.0+0.5+0.0) / 10 × 100% = 65%
```

### 标注结果记录表

执行测试后，在下方记录实际标注结果：

| Query | RR数量 | PR数量 | NR数量 | 得分 | 是否达标 |
|-------|--------|--------|--------|------|---------|
| Q01 | | | | % | ✅/❌ |
| Q02 | | | | % | ✅/❌ |
| Q03 | | | | % | ✅/❌ |
| Q04 | | | | % | ✅/❌ |
| Q05 | | | | % | ✅/❌ |
| Q06 | | | | % | ✅/❌ |
| Q07 | | | | % | ✅/❌ |
| Q08 | | | | % | ✅/❌ |
| Q09 | | | | % | ✅/❌ |
| Q10 | | | | % | ✅/❌ |
| **均值** | - | - | - | **XX%** | ✅/❌ |

---

## 测试执行脚本

### 批量检索测试脚本

```python
#!/usr/bin/env python3
"""
向量检索准确性测试脚本
用于第一阶段：文档处理与向量化
"""

import json
import time
from sentence_transformers import SentenceTransformer
from qdrant_client import QdrantClient

# 配置
MODEL_NAME = "text2vec-base-chinese"
QDRANT_URL = "http://localhost:6333"
COLLECTION_NAME = "ai_knowledge_base"
TOP_N = 10

# 测试Query
QUERIES = [
    {"id": "Q01", "query": "人工智能在金融领域的应用", "target": 80},
    {"id": "Q02", "query": "机器学习模型训练步骤", "target": 80},
    {"id": "Q03", "query": "如何使用Python进行数据分析", "target": 80},
    {"id": "Q04", "query": "深度学习反向传播算法原理", "target": 80},
    {"id": "Q05", "query": "自然语言处理关键技术", "target": 80},
    {"id": "Q06", "query": "大数据架构设计原则", "target": 80},
    {"id": "Q07", "query": "云计算资源调度方法", "target": 80},
    {"id": "Q08", "query": "区块链共识机制比较", "target": 70},
    {"id": "Q09", "query": "量化投资策略回测方法", "target": 70},
    {"id": "Q10", "query": "企业数字化转型路径", "target": 70},
]

def load_model():
    print(f"加载模型: {MODEL_NAME}...")
    model = SentenceTransformer(MODEL_NAME)
    print("✅ 模型加载成功")
    return model

def load_qdrant():
    print(f"连接Qdrant: {QDRANT_URL}...")
    client = QdrantClient(url=QDRANT_URL)
    print("✅ Qdrant连接成功")
    return client

def search_query(model, client, query_text, top_n=10):
    """执行一次检索"""
    start = time.time()
    vector = model.encode([query_text])[0]
    results = client.search(
        collection_name=COLLECTION_NAME,
        query_vector=vector.tolist(),
        limit=top_n
    )
    elapsed = time.time() - start
    return results, elapsed

def main():
    print("=" * 60)
    print("向量检索准确性测试 - 第一阶段")
    print("=" * 60)
    
    model = load_model()
    client = load_qdrant()
    
    all_results = []
    
    for q in QUERIES:
        print(f"\n执行 {q['id']}: {q['query']}")
        results, elapsed = search_query(model, client, q['query'], TOP_N)
        
        print(f"  返回 {len(results)} 条结果，耗时 {elapsed:.3f}秒")
        for i, r in enumerate(results, 1):
            print(f"  {i}. [{r.score:.4f}] {r.payload.get('filename', 'unknown')}")
        
        all_results.append({
            "id": q['id'],
            "query": q['query'],
            "target": q['target'],
            "result_count": len(results),
            "elapsed": elapsed,
            "top_results": [
                {
                    "rank": i+1,
                    "score": r.score,
                    "filename": r.payload.get('filename', 'unknown'),
                    "manual_label": ""  # 人工标注：RR/PR/NR
                }
                for i, r in enumerate(results)
            ]
        })
    
    # 保存结果
    output_file = "tests/reports/PHASE1_SEARCH_RESULTS.json"
    os.makedirs(os.path.dirname(output_file), exist_ok=True)
    
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(all_results, f, ensure_ascii=False, indent=2)
    
    print(f"\n✅ 结果已保存到: {output_file}")
    print("\n" + "=" * 60)
    print("请人工标注每条结果的相关性（RR/PR/NR）")
    print("=" * 60)

if __name__ == "__main__":
    import os
    main()
```

---

## 预期结果

| 指标 | 目标 | 说明 |
|------|------|------|
| 10个Query平均相关性 | ≥80% | 第一阶段验收门槛75% |
| Q01-Q07（简单/中等） | ≥80% | 8个Query必须达标 |
| Q08-Q10（较难） | ≥70% | 允许略低 |
| 检索响应时间P95 | <3秒 | 性能指标 |

---

**下次审查：** 人工标注完成后更新得分
