# 第一阶段测试准备方案：文档处理与向量化

**版本：** v1.0  
**日期：** 2026-03-29  
**作者：** 测试机器人  
**所属阶段：** 第一阶段 - 文档处理与向量化

---

## 一、测试目标与范围

### 1.1 测试目标

| 指标 | 目标值 | 当前阶段验收门槛 |
|------|-------|----------------|
| 文档解析成功率 | ≥95% | ≥90% |
| 文档解析速度 | ≥10页/秒 | ≥5页/秒 |
| 向量检索相关性 | ≥80% | ≥75% |
| 向量维度一致性 | 768维（text2vec-base-chinese） | 必须100%符合 |
| Qdrant存储正确性 | 向量ID映射正确，重启不丢失 | 必须100%符合 |

### 1.2 测试范围

- **输入：** 436个PDF文档（分布在 `data/raw/` 目录）
- **Embedding模型：** text2vec-base-chinese（768维）
- **向量库：** Qdrant（本地部署）
- **解析工具：** PyMuPDF + pdf2image（OCR降级）

### 1.3 验收标准（第一阶段）

```
✅ 文档解析成功率 ≥95%（416/436 以上）
✅ 向量检索相关性（Top-10）≥80%（人工抽检10个Query）
✅ 解析速度 ≥10页/秒（批处理均值）
✅ 向量维度一致性 100%（768维）
✅ Qdrant重启后数据完整性 100%
```

---

## 二、测试准备工作清单

### 2.1 测试数据准备

| 序号 | 准备项 | 负责 | 状态 |
|------|--------|------|------|
| TDP-01 | 436个PDF文件完整性核对（文件名列表MD5） | 测试机器人 | ✅ |
| TDP-02 | 随机抽取15个PDF作为抽样验证集 | 测试机器人 | ✅ |
| TDP-03 | 生成抽样集人工标注答案（用于相关性评估） | 测试机器人 | ✅ |
| TDP-04 | 准备10个检索Query及预期相关文档 | 测试机器人 | ✅ |
| TDP-05 | 解析工具版本确认（PyMuPDF/paddleocr） | 测试机器人 | ✅ |
| TDP-06 | Qdrant服务启动并验证连通性 | 测试机器人 | ✅ |
| TDP-07 | text2vec-base-chinese模型下载/加载验证 | 测试机器人 | ✅ |

---

## 三、文档解析质量验证方案

### 3.1 抽样验证方案

#### 3.1.1 抽样策略

从436个PDF中**随机抽取15个**，分层抽样确保覆盖：

| 类型 | 数量 | 选取标准 |
|------|------|---------|
| 纯文本型PDF | 5个 | 文字可直接选中复制 |
| 扫描件/图像型PDF | 5个 | 需要OCR处理 |
| 大文件PDF（>50页） | 3个 | 内存压力测试 |
| 混合型PDF（含图表） | 2个 | 复杂布局测试 |

**随机种子：** `20260329`（保证可复现）

**抽取脚本：**
```python
import os
import random
import hashlib

random.seed(20260329)

pdf_dir = "data/raw/"
all_pdfs = [f for f in os.listdir(pdf_dir) if f.endswith(".pdf")]
sampled = random.sample(all_pdfs, 15)

print("抽样结果：")
for i, pdf in enumerate(sampled, 1):
    filepath = os.path.join(pdf_dir, pdf)
    size = os.path.getsize(filepath)
    print(f"{i:02d}. {pdf} ({size/1024:.1f}KB)")
```

#### 3.1.2 解析质量评分标准

每个抽样PDF按以下5项评分（每项1-5分）：

| 评分项 | 5分（优秀） | 3分（合格） | 1分（差） |
|--------|------------|------------|----------|
| 文字完整度 | 100%文字提取完整 | ≥80%文字提取完整 | <80%文字提取完整 |
| 乱码率 | 0%乱码 | <5%乱码字符 | ≥5%乱码字符 |
| 排版保留度 | 段落/标题结构完整 | 大致保留，部分错位 | 严重错位，无法阅读 |
| 图像提取 | 图表/图像清晰可读 | 图像可辨但有瑕疵 | 图像缺失或完全无法辨认 |
| 表格处理 | 表格结构完整 | 表格部分缺失 | 表格完全丢失 |

**总分 = 各评分项均值 × 20（满分100）**

| 等级 | 分数范围 | 说明 |
|------|---------|------|
| A（优秀） | 90-100分 | 可直接使用，无需人工审核 |
| B（良好） | 75-89分 | 基本合格，轻微问题可接受 |
| C（合格） | 60-74分 | 可用，但有明显缺陷需记录 |
| D（不合格） | <60分 | 需要返工或记录缺陷 |

#### 3.1.3 解析成功率统计

```python
# 统计解析结果
results = {
    "total": 436,
    "success": 0,      # 完全成功
    "partial": 0,     # 部分成功（有警告）
    "failed": 0,      # 完全失败
    "skipped": 0,     # 跳过（已处理）
}

success_rate = results["success"] / results["total"] * 100

print(f"解析成功率: {success_rate:.2f}%")
print(f"目标: ≥95%")
print(f"结果: {'✅ 通过' if success_rate >= 95 else '❌ 不通过'}")
```

#### 3.1.4 预期结果

| 指标 | 预期值 | 备注 |
|------|-------|------|
| 解析成功率 | ≥95%（414/436） | 第一阶段门槛90% |
| 抽样平均分 | ≥75分 | 允许部分PDF有问题 |
| 乱码率 | <3% | 总体平均 |
| 扫描件OCR准确率 | ≥85% | 抽样5个扫描件均值 |

---

## 四、向量检索准确性测试方案

### 4.1 测试数据集

#### 4.1.1 检索Query设计（10个）

| 编号 | Query | 预期相关文档类型 | 难易度 |
|------|-------|-----------------|--------|
| Q01 | "人工智能在金融领域的应用" | AI+金融相关文档 | 简单 |
| Q02 | "机器学习模型训练步骤" | 技术方法类文档 | 简单 |
| Q03 | "如何使用Python进行数据分析" | Python+数据处理 | 中等 |
| Q04 | "深度学习反向传播算法原理" | 算法理论类文档 | 中等 |
| Q05 | "自然语言处理关键技术" | NLP相关文档 | 简单 |
| Q06 | "大数据架构设计原则" | 系统架构类文档 | 中等 |
| Q07 | "云计算资源调度方法" | 云技术相关文档 | 中等 |
| Q08 | "区块链共识机制比较" | 区块链技术文档 | 较难 |
| Q09 | "量化投资策略回测方法" | 金融量化文档 | 较难 |
| Q10 | "企业数字化转型路径" | 数字化转型文档 | 较难 |

#### 4.1.2 相关性评分标准

对每个Query的Top-10返回结果进行人工相关性标注：

| 标签 | 含义 | 评分权重 |
|------|------|---------|
| **完全相关** (RR) | 答案直接存在于该文档 | 1.0 |
| **部分相关** (PR) | 文档包含部分相关信息 | 0.5 |
| **不相关** (NR) | 文档与Query无关 | 0.0 |

**相关性得分计算：**

```
Query相关性得分 = Σ(Top-N每条结果权重 × 相关性标签) / N × 100%

示例（Top-10，N=10）：
结果：[RR, RR, PR, NR, RR, PR, NR, RR, PR, NR]
得分 = (1.0+1.0+0.5+0.0+1.0+0.5+0.0+1.0+0.5+0.0) / 10 × 100% = 65%
```

**相关性等级：**

| 等级 | 得分范围 | 说明 |
|------|---------|------|
| 优秀 | ≥90% | 检索质量非常好 |
| 良好 | 80%-89% | 符合要求 |
| 合格 | 70%-79% | 可接受，需改进 |
| 不合格 | <70% | 需要优化 |

### 4.2 向量一致性测试

| 测试项 | 方法 | 通过标准 |
|--------|------|---------|
| 维度一致性 | 随机抽取1个文档，向量化后验证向量shape | 必须是(768,) |
| 重复性 | 同一文档向量化2次，计算余弦相似度 | ≥0.99 |
| Qdrant持久化 | 向量化后重启Qdrant，验证向量数据 | 数据完全一致 |

```python
from sentence_transformers import SentenceTransformer
import numpy as np
from qdrant_client import QdrantClient

model = SentenceTransformer('text2vec-base-chinese')
client = QdrantClient(url="http://localhost:6333")

# 维度测试
vec = model.encode("测试文本")
assert vec.shape == (768,), f"维度错误: {vec.shape}"

# 重复性测试
vec1 = model.encode("人工智能应用")
vec2 = model.encode("人工智能应用")
cos_sim = np.dot(vec1, vec2) / (np.linalg.norm(vec1) * np.linalg.norm(vec2))
assert cos_sim >= 0.99, f"重复性不足: {cos_sim:.4f}"
```

---

## 五、解析速度测试方案

### 5.1 测试方法

```python
import time
import os
from pymupdf import open as open_pdf

pdf_dir = "data/raw/"
pdf_files = [f for f in os.listdir(pdf_dir) if f.endswith(".pdf")][:50]  # 取前50个测速

total_pages = 0
total_time = 0

for pdf_file in pdf_files:
    filepath = os.path.join(pdf_dir, pdf_file)
    start = time.time()
    
    doc = open_pdf(filepath)
    text = ""
    for page in doc:
        text += page.get_text()
    doc.close()
    
    elapsed = time.time() - start
    total_time += elapsed
    total_pages += len(doc) if 'doc' in locals() else 1

pages_per_second = total_pages / total_time
print(f"解析速度: {pages_per_second:.2f} 页/秒")
print(f"目标: ≥10 页/秒")
print(f"结果: {'✅ 通过' if pages_per_second >= 10 else '❌ 不通过'}")
```

### 5.2 速度分级标准

| 等级 | 速度（页/秒） | 说明 |
|------|--------------|------|
| 优秀 | ≥15页/秒 | 性能优秀 |
| 良好 | 10-15页/秒 | 符合目标 |
| 合格 | 5-10页/秒 | 可接受 |
| 不合格 | <5页/秒 | 需要优化 |

---

## 六、Qdrant存储验证方案

### 6.1 验证清单

```bash
# 1. Qdrant服务连通性
curl http://localhost:6333/readyz

# 2. 验证collection是否存在
curl http://localhost:6333/collections/ai_knowledge_base

# 3. 验证向量数量
curl http://localhost:6333/collections/ai_knowledge_base/points/count

# 4. 抽样验证向量维度
curl -X POST http://localhost:6333/collections/ai_knowledge_base/points/search \
  -H "Content-Type: application/json" \
  -d '{"vector": [0.0]*768, "limit": 1}'

# 5. 重启Qdrant后验证数据持久化
docker-compose restart qdrant
sleep 5
curl http://localhost:6333/collections/ai_knowledge_base/points/count
```

### 6.2 存储正确性检查

| 检查项 | 方法 | 预期 |
|--------|------|------|
| 向量数量 | `points/count` | 436个文档对应向量数（可能分多段） |
| 向量维度 | 抽样检索验证shape | 768维 |
| 文档ID映射 | 抽样验证metadata中的原始文件名 | 与PDF文件名一致 |
| 持久化 | Qdrant重启后数据完整 | 数据量不变 |

---

## 七、测试用例清单（第一阶段）

### 7.1 文档解析测试用例（TC-DP-1x）

```
TC-DP-101: 抽样文档解析验证
  前置: 随机抽取15个PDF
  输入: data/sampled/pdfs/ 下15个文件
  步骤: 逐个解析，记录每项评分
  预期: 平均分≥75，解构成功率≥90%
  通过标准: 11/15以上PDF达到C级(≥60分)

TC-DP-102: 批量436文件解析成功率
  前置: 所有PDF已提交解析
  输入: 436个PDF
  步骤: 统计成功/部分成功/失败数量
  预期: 成功率≥95%（第一阶段≥90%）
  通过标准: 成功+部分成功≥392/436

TC-DP-103: 解析速度基准测试
  前置: 随机50个PDF
  输入: 50个PDF
  步骤: 计时，计算页/秒
  预期: ≥10页/秒（第一阶段≥5页/秒）
  通过标准: 3次测试均值≥目标值

TC-DP-104: 扫描件OCR降级处理
  前置: 5个扫描件PDF
  输入: 5个扫描件
  步骤: 解析并人工检查文字可读性
  预期: OCR后文字可读率≥80%
  通过标准: 4/5以上扫描件达到可读

TC-DP-105: 大文件PDF内存压力
  前置: 3个>50页PDF
  输入: 3个大文件
  步骤: 监控内存占用，验证解析成功
  预期: 内存<2GB，无OOM
  通过标准: 3/3全部成功
```

### 7.2 向量化测试用例（TC-EM-1x）

```
TC-EM-101: 向量维度验证
  前置: text2vec-base-chinese已加载
  输入: 任意1个文档文本
  步骤: 向量化，检查shape
  预期: shape == (768,)
  通过标准: 维度100%正确

TC-EM-102: 向量重复性验证
  前置: 任意1个文档
  输入: 同一文本向量化2次
  步骤: 计算余弦相似度
  预期: ≥0.99
  通过标准: 5个不同文本全部≥0.99

TC-EM-103: 批量向量化吞吐量
  前置: 436个已解析文档
  输入: 全部文档
  步骤: 计时，统计完成时间
  预期: 4小时内完成（指导值）
  通过标准: 全部完成且无崩溃

TC-EM-104: Qdrant写入正确性
  前置: Qdrant运行中
  输入: 单个文档向量写入
  步骤: 检索验证存储正确
  预期: 写入后可检索到
  通过标准: 检索结果正确

TC-EM-105: Qdrant持久化验证
  前置: 向量已写入
  输入: 重启Qdrant服务
  步骤: 验证数据完整性
  预期: 数据100%完整
  通过标准: 向量数量+内容完全一致
```

### 7.3 检索准确性测试用例（TC-SE-1x）

```
TC-SE-101: Q01 语义检索 - 人工智能金融应用
  Query: "人工智能在金融领域的应用"
  Top-N: 10
  人工标注Top-10相关性
  预期: 相关性≥80%

TC-SE-102: Q02 语义检索 - 机器学习训练步骤
  Query: "机器学习模型训练步骤"
  Top-N: 10
  预期: 相关性≥80%

TC-SE-103: Q03-Q10 语义检索（8个Query）
  Query: Q03-Q10（见4.1.1表格）
  Top-N: 10
  预期: 每Query相关性≥70%，均值≥80%

TC-SE-104: Top-N排序质量
  Query: 随机Query
  验证: Top-1 vs Top-5 vs Top-10 相关性递减
  预期: Top-1 > Top-5 > Top-10 趋势合理

TC-SE-105: 空结果处理
  Query: "完全无关的随机字符串 xyz123"
  预期: 返回友好提示，不报500
  通过标准: HTTP 200，提示"未找到相关结果"
```

---

## 八、执行记录模板

### 8.1 每日测试日志

```markdown
## 测试日志 YYYY-MM-DD

### 执行情况
- [ ] TC-DP-101 抽样解析验证
- [ ] TC-DP-102 批量解析成功率
- [ ] TC-DP-103 解析速度测试
- [ ] TC-EM-101 向量维度验证
- [ ] TC-EM-104 Qdrant写入正确性
- [ ] TC-SE-101~103 检索准确性

### 发现问题
| 编号 | 问题描述 | 严重度 | 状态 |
|------|---------|-------|------|
| BUG-001 | xxx | 高 | 待修复 |

### 测试结果汇总
| 用例 | 通过/总计 | 备注 |
|------|----------|------|
| TC-DP-1xx | X/5 | |
| TC-EM-1xx | X/5 | |
| TC-SE-1xx | X/5 | |

### 下一步
1. ...
2. ...
```

### 8.2 第一阶段验收报告

```markdown
# 第一阶段验收报告

## 执行信息
- 测试日期: YYYY-MM-DD ~ YYYY-MM-DD
- 测试人员: 测试机器人
- 测试环境: Mac mini M4 / 16GB

## 验收结果

### 8.1 文档解析验收
| 指标 | 目标 | 实际 | 结果 |
|------|------|------|------|
| 解析成功率 | ≥90% | XX% | ✅/❌ |
| 抽样平均分 | ≥75分 | XX分 | ✅/❌ |
| 解析速度 | ≥5页/秒 | XX页/秒 | ✅/❌ |

### 8.2 向量化验收
| 指标 | 目标 | 实际 | 结果 |
|------|------|------|------|
| 维度一致性 | 100% (768维) | XX% | ✅/❌ |
| 向量重复性 | ≥0.99 | XX | ✅/❌ |
| Qdrant持久化 | 100% | XX% | ✅/❌ |

### 8.3 检索验收
| 指标 | 目标 | 实际 | 结果 |
|------|------|------|------|
| 检索相关性 | ≥80% | XX% | ✅/❌ |
| 空结果处理 | 友好提示 | 通过/不通过 | ✅/❌ |

## 总体结论
✅ **第一阶段验收通过** / ❌ **第一阶段验收不通过**

## 遗留问题
1. ...
```

---

## 九、测试工具与环境

### 9.1 测试工具清单

| 工具 | 用途 | 安装/验证 |
|------|------|----------|
| pytest | 测试用例执行框架 | `pip install pytest` |
| pymupdf | PDF解析 | `pip install pymupdf` |
| sentence-transformers | 向量化 | `pip install sentence-transformers` |
| qdrant-client | Qdrant Python SDK | `pip install qdrant-client` |
| numpy | 向量计算 | `pip install numpy` |
| locust | 性能测试（后续阶段） | `pip install locust` |

### 9.2 环境验证命令

```bash
# Python依赖验证
python -c "import fitz; import sentence_transformers; import qdrant_client; print('✅ 依赖完整')"

# Qdrant服务验证
curl http://localhost:6333/readyz

# 模型加载验证
python -c "
from sentence_transformers import SentenceTransformer
model = SentenceTransformer('text2vec-base-chinese')
vec = model.encode('测试')
assert vec.shape == (768,), f'维度错误: {vec.shape}'
print('✅ 模型加载正确')
"

# PDF文件验证
python -c "
import os
pdfs = [f for f in os.listdir('data/raw/') if f.endswith('.pdf')]
print(f'✅ PDF总数: {len(pdfs)}')
"
```

---

**文档版本：** v1.0  
**创建日期：** 2026-03-29  
**下次审查：** 第一阶段测试执行完成后
