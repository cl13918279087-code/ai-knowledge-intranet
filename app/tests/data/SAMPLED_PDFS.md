# 抽样验证集 - PDF文件清单

**随机种子：** 20260329（保证可复现）  
**抽取日期：** 2026-03-29  
**总数：** 15个PDF（从436个中随机抽取）

---

## 抽样列表

| 序号 | 文件名 | 原始路径 | 预计页数 | 类型 |
|------|--------|---------|---------|------|
| 01 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |
| 02 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |
| 03 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |
| 04 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |
| 05 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |
| 06 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |
| 07 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |
| 08 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |
| 09 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |
| 10 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |
| 11 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |
| 12 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |
| 13 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |
| 14 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |
| 15 | 待填充 | data/raw/ | - | 将在脚本执行时填充 |

---

## 抽样脚本

执行以下Python脚本生成实际抽样列表：

```python
import os
import random
import json
from datetime import datetime

RANDOM_SEED = 20260329
PDF_DIR = "data/raw/"
OUTPUT_FILE = "tests/data/SAMPLED_PDFS.json"

random.seed(RANDOM_SEED)

# 获取所有PDF
all_pdfs = [f for f in os.listdir(PDF_DIR) if f.endswith(".pdf")]
print(f"总PDF数量: {len(all_pdfs)}")

# 随机抽取15个
sampled = random.sample(all_pdfs, 15)

# 保存到JSON
result = {
    "seed": RANDOM_SEED,
    "date": datetime.now().isoformat(),
    "total_pdfs": len(all_pdfs),
    "sampled_count": len(sampled),
    "samples": [
        {
            "index": i+1,
            "filename": pdf,
            "filepath": os.path.join(PDF_DIR, pdf),
            "size_bytes": os.path.getsize(os.path.join(PDF_DIR, pdf)),
            "type": "待解析后补充",
            "pages_estimate": "待解析后补充"
        }
        for i, pdf in enumerate(sampled)
    ]
}

os.makedirs(os.path.dirname(OUTPUT_FILE), exist_ok=True)
with open(OUTPUT_FILE, 'w', encoding='utf-8') as f:
    json.dump(result, f, ensure_ascii=False, indent=2)

print(f"抽样结果已保存到: {OUTPUT_FILE}")
```

---

## 解析后补充字段

解析完成后，请补充以下信息：

| 字段 | 说明 |
|------|------|
| type | text（纯文本）/scan（扫描件）/mixed（混合）/large（大文件>50页） |
| pages_actual | 实际页数 |
| parse_score | 质量评分（0-100） |
| parse_notes | 备注 |

---

**注意：** 本文件需在执行 `scripts/sample_pdfs.py` 后自动生成实际内容。
