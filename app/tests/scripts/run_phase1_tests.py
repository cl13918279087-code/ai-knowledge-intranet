#!/usr/bin/env python3
"""
第一阶段测试执行脚本：文档处理与向量化
AI知识库建设项目

用法:
    python scripts/run_phase1_tests.py [--all] [--dp] [--em] [--se]

依赖:
    pip install pymupdf sentence-transformers qdrant-client numpy tqdm
"""

import os
import sys
import json
import time
import random
import argparse
from datetime import datetime
from pathlib import Path

# 添加项目根目录到路径
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

try:
    import fitz  # PyMuPDF
    import numpy as np
    from sentence_transformers import SentenceTransformer
    from qdrant_client import QdrantClient
    from tqdm import tqdm
except ImportError as e:
    print(f"❌ 缺少依赖: {e}")
    print("请运行: pip install pymupdf sentence-transformers qdrant-client numpy tqdm")
    sys.exit(1)


# ==================== 配置 ====================
CONFIG = {
    "pdf_dir": "data/raw/",
    "collection_name": "ai_knowledge_base",
    "model_name": "text2vec-base-chinese",
    "qdrant_url": "http://localhost:6333",
    "random_seed": 20260329,
    "sample_size": 15,
    "sample_dir": "tests/data/sampled/",
    "report_dir": "tests/reports/",
}


# ==================== 辅助函数 ====================

def log(msg, level="INFO"):
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{timestamp}] [{level}] {msg}")


def save_report(data, filename):
    """保存报告到JSON"""
    os.makedirs(CONFIG["report_dir"], exist_ok=True)
    filepath = os.path.join(CONFIG["report_dir"], filename)
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    log(f"报告已保存: {filepath}")


def get_pdf_page_count(filepath):
    """获取PDF页数"""
    try:
        doc = fitz.open(filepath)
        pages = len(doc)
        doc.close()
        return pages
    except Exception as e:
        log(f"无法读取PDF: {filepath}, 错误: {e}", "WARN")
        return 0


# ==================== TC-DP: 文档解析测试 ====================

class TestDocumentParsing:
    """文档解析测试用例组"""

    @staticmethod
    def tc_dp_101_sample_parsing():
        """
        TC-DP-101: 抽样文档解析验证
        目标: 平均分≥75，解析成功率≥90%
        """
        log("=" * 50)
        log("执行 TC-DP-101: 抽样文档解析验证")
        log("=" * 50)

        pdf_dir = CONFIG["pdf_dir"]
        all_pdfs = [f for f in os.listdir(pdf_dir) if f.endswith(".pdf")]

        if not all_pdfs:
            log(f"❌ PDF目录为空: {pdf_dir}", "ERROR")
            return {"passed": False, "reason": "PDF目录为空"}

        # 随机抽样
        random.seed(CONFIG["random_seed"])
        sampled = random.sample(all_pdfs, min(CONFIG["sample_size"], len(all_pdfs)))

        os.makedirs(CONFIG["sample_dir"], exist_ok=True)

        results = []
        total_score = 0
        success_count = 0

        for i, pdf_name in enumerate(sampled, 1):
            filepath = os.path.join(pdf_dir, pdf_name)
            log(f"  [{i:02d}/{len(sampled)}] 解析: {pdf_name}")

            try:
                start = time.time()
                doc = fitz.open(filepath)
                pages = len(doc)

                full_text = ""
                image_count = 0
                for page in doc:
                    full_text += page.get_text()
                    image_list = page.get_images()
                    image_count += len(image_list)
                doc.close()

                elapsed = time.time() - start

                # 简单评分：文字数量、乱码率
                text_len = len(full_text)
                chinese_chars = sum(1 for c in full_text if '\u4e00' <= c <= '\u9fff')
                garbled_rate = 1.0 - (chinese_chars / max(text_len, 1))

                # 评分项（满分100）
                # 文字完整度（40分）
                text_score = min(40, text_len / 100)  # 每100字符1分
                # 乱码率（30分）
                garbled_score = max(0, 30 * (1 - garbled_rate * 5))
                # 页数/图表（30分）
                content_score = min(30, pages * 2 + image_count)

                total_item_score = text_score + garbled_score + content_score
                total_score += total_item_score
                success_count += 1

                result = {
                    "filename": pdf_name,
                    "pages": pages,
                    "text_length": text_len,
                    "image_count": image_count,
                    "chinese_ratio": chinese_chars / max(text_len, 1),
                    "garbled_rate": round(garbled_rate, 4),
                    "parse_time": round(elapsed, 3),
                    "score": round(total_item_score, 1),
                    "grade": "A" if total_item_score >= 90 else "B" if total_item_score >= 75 else "C" if total_item_score >= 60 else "D"
                }
                results.append(result)

                log(f"       页数={pages}, 文字={text_len}, 评分={result['score']:.1f}分({result['grade']})")

            except Exception as e:
                log(f"       ❌ 解析失败: {e}", "ERROR")
                results.append({
                    "filename": pdf_name,
                    "error": str(e),
                    "score": 0,
                    "grade": "F"
                })

        avg_score = total_score / len(results) if results else 0
        pass_count = sum(1 for r in results if r.get("score", 0) >= 60)
        success_rate = success_count / len(results) * 100 if results else 0

        report = {
            "test_id": "TC-DP-101",
            "description": "抽样文档解析验证",
            "total_sampled": len(results),
            "success_count": success_count,
            "success_rate": round(success_rate, 2),
            "average_score": round(avg_score, 2),
            "pass_count": pass_count,
            "target_score": 75,
            "target_success_rate": 90,
            "passed": avg_score >= 75 and success_rate >= 90,
            "results": results,
            "timestamp": datetime.now().isoformat()
        }

        save_report(report, "TC_DP_101_results.json")

        log("\n📊 TC-DP-101 结果汇总:")
        log(f"   抽样数: {len(results)}")
        log(f"   成功率: {success_rate:.2f}% (目标≥90%)")
        log(f"   平均分: {avg_score:.2f} (目标≥75)")
        log(f"   通过: {report['passed']}")

        return report

    @staticmethod
    def tc_dp_102_batch_success_rate():
        """
        TC-DP-102: 批量436文件解析成功率
        目标: 成功率≥95% (第一阶段≥90%)
        """
        log("=" * 50)
        log("执行 TC-DP-102: 批量解析成功率统计")
        log("=" * 50)

        pdf_dir = CONFIG["pdf_dir"]
        all_pdfs = [f for f in os.listdir(pdf_dir) if f.endswith(".pdf")]

        total = len(all_pdfs)
        success = 0
        failed = 0
        failed_files = []

        log(f"开始解析 {total} 个PDF文件...")

        for i, pdf_name in enumerate(tqdm(all_pdfs, desc="解析进度"), 1):  # noqa: B007
            filepath = os.path.join(pdf_dir, pdf_name)
            try:
                doc = fitz.open(filepath)
                text = doc[0].get_text()  # noqa: F841
                doc.close()
                success += 1
            except Exception as e:
                failed += 1
                failed_files.append({"filename": pdf_name, "error": str(e)})

        success_rate = success / total * 100 if total > 0 else 0
        phase1_target = 90.0  # 第一阶段目标

        report = {
            "test_id": "TC-DP-102",
            "description": "批量436文件解析成功率",
            "total": total,
            "success": success,
            "failed": failed,
            "success_rate": round(success_rate, 2),
            "phase1_target": phase1_target,
            "passed": success_rate >= phase1_target,
            "failed_files": failed_files[:50],  # 最多记录50个失败文件
            "timestamp": datetime.now().isoformat()
        }

        save_report(report, "TC_DP_102_results.json")

        log("\n📊 TC-DP-102 结果汇总:")
        log(f"   总数: {total}")
        log(f"   成功: {success}")
        log(f"   失败: {failed}")
        log(f"   成功率: {success_rate:.2f}% (第一阶段目标≥{phase1_target}%)")
        log(f"   通过: {report['passed']}")

        return report

    @staticmethod
    def tc_dp_103_parse_speed():
        """
        TC-DP-103: 解析速度基准测试
        目标: ≥10页/秒 (第一阶段≥5页/秒)
        """
        log("=" * 50)
        log("执行 TC-DP-103: 解析速度测试")
        log("=" * 50)

        pdf_dir = CONFIG["pdf_dir"]
        all_pdfs = [f for f in os.listdir(pdf_dir) if f.endswith(".pdf")]

        # 取前50个测试
        test_pdfs = all_pdfs[:50]

        total_pages = 0
        total_time = 0
        results = []

        for pdf_name in tqdm(test_pdfs, desc="速度测试"):
            filepath = os.path.join(pdf_dir, pdf_name)
            try:
                start = time.time()
                doc = fitz.open(filepath)
                pages = len(doc)
                for page in doc:
                    page.get_text()
                doc.close()
                elapsed = time.time() - start

                pages_per_sec = pages / elapsed if elapsed > 0 else 0
                total_pages += pages
                total_time += elapsed

                results.append({
                    "filename": pdf_name,
                    "pages": pages,
                    "time": round(elapsed, 3),
                    "pages_per_sec": round(pages_per_sec, 2)
                })
            except Exception as e:
                log(f"   ⚠️ 解析失败: {pdf_name}: {e}", "WARN")

        avg_pages_per_sec = total_pages / total_time if total_time > 0 else 0
        phase1_target = 5.0  # 第一阶段目标

        report = {
            "test_id": "TC-DP-103",
            "description": "解析速度基准测试",
            "test_sample_size": len(test_pdfs),
            "total_pages": total_pages,
            "total_time": round(total_time, 2),
            "average_pages_per_sec": round(avg_pages_per_sec, 2),
            "phase1_target": phase1_target,
            "final_target": 10.0,
            "passed": avg_pages_per_sec >= phase1_target,
            "results": results,
            "timestamp": datetime.now().isoformat()
        }

        save_report(report, "TC_DP_103_results.json")

        log("\n📊 TC-DP-103 结果汇总:")
        log(f"   测试样本: {len(test_pdfs)}个PDF, 共{total_pages}页")
        log(f"   总耗时: {total_time:.2f}秒")
        log(f"   平均速度: {avg_pages_per_sec:.2f}页/秒")
        log(f"   第一阶段目标: ≥{phase1_target}页/秒")
        log("   最终目标: ≥10页/秒")
        log(f"   第一阶段通过: {report['passed']}")

        return report


# ==================== TC-EM: 向量化测试 ====================

class TestEmbedding:
    """向量化测试用例组"""

    @staticmethod
    def tc_em_101_dimension_check():
        """
        TC-EM-101: 向量维度验证
        目标: 维度必须是768维，100%正确
        """
        log("=" * 50)
        log("执行 TC-EM-101: 向量维度验证")
        log("=" * 50)

        try:
            log(f"加载模型: {CONFIG['model_name']}")
            model = SentenceTransformer(CONFIG['model_name'])

            test_texts = [
                "人工智能在金融领域的应用",
                "机器学习模型训练步骤",
                "深度学习反向传播算法原理",
            ]

            all_correct = True
            results = []

            for text in test_texts:
                vec = model.encode(text)
                is_correct = vec.shape == (768,)
                all_correct = all_correct and is_correct

                results.append({
                    "text": text[:20] + "..." if len(text) > 20 else text,
                    "shape": vec.shape,
                    "is_correct": is_correct
                })

                log(f"   文本: {text[:30]}...")
                log(f"   维度: {vec.shape} - {'✅' if is_correct else '❌'}")

            report = {
                "test_id": "TC-EM-101",
                "description": "向量维度验证",
                "model": CONFIG['model_name'],
                "expected_dimension": 768,
                "all_correct": all_correct,
                "passed": all_correct,
                "results": results,
                "timestamp": datetime.now().isoformat()
            }

            save_report(report, "TC_EM_101_results.json")

            log(f"\n📊 TC-EM-101 结果: {'✅ 通过' if all_correct else '❌ 失败'}")

            return report

        except Exception as e:
            log(f"❌ 模型加载失败: {e}", "ERROR")
            return {"test_id": "TC-EM-101", "passed": False, "error": str(e)}

    @staticmethod
    def tc_em_102_consistency():
        """
        TC-EM-102: 向量重复性验证
        目标: 同一文本两次向量化，余弦相似度≥0.99
        """
        log("=" * 50)
        log("执行 TC-EM-102: 向量重复性验证")
        log("=" * 50)

        try:
            model = SentenceTransformer(CONFIG['model_name'])

            test_texts = [
                "人工智能在金融领域的应用",
                "机器学习模型训练步骤",
                "Python数据分析方法",
                "深度学习反向传播原理",
                "自然语言处理技术"
            ]

            all_passed = True
            results = []

            for text in test_texts:
                vec1 = model.encode(text)
                vec2 = model.encode(text)

                cos_sim = np.dot(vec1, vec2) / (np.linalg.norm(vec1) * np.linalg.norm(vec2))
                is_passed = cos_sim >= 0.99
                all_passed = all_passed and is_passed

                results.append({
                    "text": text,
                    "cosine_similarity": round(float(cos_sim), 6),
                    "passed": is_passed
                })

                log(f"   文本: {text}")
                log(f"   余弦相似度: {cos_sim:.6f} - {'✅' if is_passed else '❌'}")

            report = {
                "test_id": "TC-EM-102",
                "description": "向量重复性验证",
                "target": 0.99,
                "all_passed": all_passed,
                "passed": all_passed,
                "results": results,
                "timestamp": datetime.now().isoformat()
            }

            save_report(report, "TC_EM_102_results.json")

            log(f"\n📊 TC-EM-102 结果: {'✅ 通过' if all_passed else '❌ 失败'}")

            return report

        except Exception as e:
            log(f"❌ 测试失败: {e}", "ERROR")
            return {"test_id": "TC-EM-102", "passed": False, "error": str(e)}


# ==================== TC-SE: 检索测试 ====================

class TestSearch:
    """检索测试用例组"""

    @staticmethod
    def tc_se_101_search_accuracy():
        """
        TC-SE-101: 向量检索准确性测试（10个Query）
        目标: 相关性≥80%
        """
        log("=" * 50)
        log("执行 TC-SE-101: 向量检索准确性测试")
        log("=" * 50)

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

        try:
            log(f"加载模型: {CONFIG['model_name']}")
            model = SentenceTransformer(CONFIG['model_name'])

            log(f"连接Qdrant: {CONFIG['qdrant_url']}")
            client = QdrantClient(url=CONFIG['qdrant_url'])

            results = []
            total_score = 0
            total_count = 0

            for q in QUERIES:
                log(f"\n  {q['id']}: {q['query']}")

                vector = model.encode([q['query']])[0]
                search_results = client.search(
                    collection_name=CONFIG['collection_name'],
                    query_vector=vector.tolist(),
                    limit=10
                )

                log(f"       返回 {len(search_results)} 条结果")

                q_results = []
                for i, r in enumerate(search_results, 1):
                    filename = r.payload.get('filename', 'unknown')
                    score = r.score
                    log(f"       {i}. [{score:.4f}] {filename}")
                    q_results.append({
                        "rank": i,
                        "filename": filename,
                        "score": round(score, 4)
                    })

                # 注意：这里返回的是原始相似度分数，不是人工标注的相关性
                # 实际相关性需要人工标注RR/PR/NR
                avg_score = np.mean([r['score'] for r in q_results]) if q_results else 0

                results.append({
                    "query_id": q['id'],
                    "query": q['query'],
                    "target": q['target'],
                    "result_count": len(search_results),
                    "avg_similarity": round(float(avg_score), 4),
                    "top_results": q_results,
                    "manual_label_required": True  # 需要人工标注
                })

                total_score += avg_score
                total_count += 1

            avg_overall = total_score / total_count if total_count > 0 else 0

            report = {
                "test_id": "TC-SE-101",
                "description": "向量检索准确性测试",
                "target": "≥75% (第一阶段) / ≥80% (最终)",
                "query_count": len(QUERIES),
                "average_similarity": round(float(avg_overall), 4),
                "note": "相似度分数仅供参考，需人工标注RR/PR/NR计算真实相关性",
                "results": results,
                "timestamp": datetime.now().isoformat()
            }

            save_report(report, "TC_SE_101_results.json")

            log("\n📊 TC-SE-101 结果汇总:")
            log(f"   Query数量: {len(QUERIES)}")
            log(f"   平均相似度: {avg_overall:.4f}")
            log("   ⚠️ 注意: 需人工标注计算真实相关性")

            return report

        except Exception as e:
            log(f"❌ 测试失败: {e}", "ERROR")
            import traceback
            traceback.print_exc()
            return {"test_id": "TC-SE-101", "passed": False, "error": str(e)}


# ==================== 主函数 ====================

def main():
    parser = argparse.ArgumentParser(description="第一阶段测试执行脚本")
    parser.add_argument("--all", action="store_true", help="执行所有测试")
    parser.add_argument("--dp", action="store_true", help="执行文档解析测试")
    parser.add_argument("--em", action="store_true", help="执行向量化测试")
    parser.add_argument("--se", action="store_true", help="执行检索测试")
    parser.add_argument("--list", action="store_true", help="列出所有测试用例")

    args = parser.parse_args()

    if args.list:
        print("可用测试用例:")
        print("  TC-DP-101: 抽样文档解析验证")
        print("  TC-DP-102: 批量解析成功率")
        print("  TC-DP-103: 解析速度测试")
        print("  TC-EM-101: 向量维度验证")
        print("  TC-EM-102: 向量重复性验证")
        print("  TC-SE-101: 向量检索准确性测试")
        return

    if not any([args.all, args.dp, args.em, args.se]):
        print("请指定测试范围，或使用 --all 执行所有测试")
        print("用法: python scripts/run_phase1_tests.py --all")
        print("可用选项:")
        print("  --all  执行所有测试")
        print("  --dp   执行文档解析测试")
        print("  --em   执行向量化测试")
        print("  --se   执行检索测试")
        print("  --list 列出所有测试用例")
        return

    print("=" * 60)
    print("AI知识库建设项目 - 第一阶段测试")
    print(f"时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)

    all_results = {}

    if args.all or args.dp:
        log("\n" + "=" * 50)
        log("开始文档解析测试")
        log("=" * 50)
        all_results["TC-DP-101"] = TestDocumentParsing.tc_dp_101_sample_parsing()
        all_results["TC-DP-102"] = TestDocumentParsing.tc_dp_102_batch_success_rate()
        all_results["TC-DP-103"] = TestDocumentParsing.tc_dp_103_parse_speed()

    if args.all or args.em:
        log("\n" + "=" * 50)
        log("开始向量化测试")
        log("=" * 50)
        all_results["TC-EM-101"] = TestEmbedding.tc_em_101_dimension_check()
        all_results["TC-EM-102"] = TestEmbedding.tc_em_102_consistency()

    if args.all or args.se:
        log("\n" + "=" * 50)
        log("开始检索测试")
        log("=" * 50)
        all_results["TC-SE-101"] = TestSearch.tc_se_101_search_accuracy()

    # 汇总报告
    log("\n" + "=" * 60)
    log("第一阶段测试汇总")
    log("=" * 60)

    passed = sum(1 for r in all_results.values() if r.get("passed", False))
    total = len(all_results)

    for test_id, result in all_results.items():
        status = "✅ 通过" if result.get("passed") else "❌ 失败"
        log(f"  {test_id}: {status}")

    log(f"\n总计: {passed}/{total} 通过")

    # 保存汇总
    save_report({
        "phase": "Phase 1 - 文档处理与向量化",
        "timestamp": datetime.now().isoformat(),
        "summary": {"passed": passed, "total": total},
        "results": all_results
    }, "PHASE1_SUMMARY.json")


if __name__ == "__main__":
    main()
