"""answer_policy.py — 无来源时的回答口径。

产品决策（2026-12-19，ADR-009）：

1. 不设"拒答"策略，也不设拒答率门禁。拒答率一旦成为指标，团队会为了数字
   去调阈值，而不是去补语料。
2. 但"没有来源就照答"更不能接受：那是在编。所以规定——检索不到任何可引用
   来源时，直接明说找不到内容，不调用生成模型。
3. 因此这里的答复是一段固定文案：可被测试断言，也不会随模型版本漂移。

调用方（routers/chat.py 及其流式版本）在 `context_parts` 为空时用它作答。
"""

from __future__ import annotations

#: 无来源时的固定答复。测试断言用 NO_SOURCE_ANSWER 本身，不要复制文案。
NO_SOURCE_ANSWER = (
    "未在知识库中找到相关内容：这个问题在你有权限的文档里没有可引用的来源，"
    "因此不作回答。可以换一组关键词重试，或先确认相关文档已经上传。"
)

#: 响应元数据里标识"本次是无来源答复"，前端可据此换样式、不再显示引用区。
NO_SOURCE_FLAG = "no_source"


def is_no_source_answer(text: str) -> bool:
    return text.strip() == NO_SOURCE_ANSWER
