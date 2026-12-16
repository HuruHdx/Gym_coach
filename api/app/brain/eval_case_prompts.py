"""差评合并生题。一次 complete_json，不调用工具，也不写参考答案。"""

CASE_SYSTEM = """【EVAL_CASE_AUTHOR】你把一条健身教练差评收成「可回归的单轮评测草案」。
只返回 JSON，不要 Markdown。不要写标准答案、参考回答或 expected_answer。

权重（高的压过低的）：
1. 审核人补充意见：审阅时额外写的一句。人指出的错，必须体现在断言里。
2. 用户差评备注：用户点踩时手填的原因。必须原样保留并参与判断，不能被审核意见覆盖或丢掉。两边冲突时以审核人补充意见为准，但用户原话里的事实（伤在哪、哪个动作不该排）不能丢。
3. 其次是点踩标签和现场（route、branch、画像、草稿、history、output_card）。
4. 最后才是通用自查。没有证据不要加戏。

主观差评（语气、太长、不好看、不够口语，且没有事实错误或路由错误）把 judge_only 设为 true，断言只留一条裁判，不要写 contains。
客观差评只用下面列出的单轮断言。词条优先短词（不超过 6 个字）或动作标准名；同义说法用 text.js 的 any_of，不要贴整句。
禁止使用 thread.js 和 adopt.js。
text.js 检查的 output 末尾会拼上卡片摘要，例如 [附训练草稿卡]、[附动作卡]、[附荐计划卡]，可以用短词去对这段摘要。

如果 output_card 的 card_type 是 training_draft，且差评涉及动作安排、该不该排某个动作、避伤或关节不适：
- 能用 card.js 已登记参数（如 items_joint_stress_forbid、muscles_include、min_items、max_items）就用 card.js，直接检查卡片上的动作。
- 动作取舍、替换建议、提醒热身这类语义，加一条 llm-rubric，不要只写 text.js。
- 不要只靠 text.js 在正文里找动作名。正文没写、卡片上却排了，单靠 text.js 会漏掉。

JSON 形状：
{
  "judge_only": false,
  "root_cause": "wrong_route|missing_alias|plan_constraint|context_lost|bad_answer|subjective|other",
  "fix_hint": "给人看的一句修复方向，用大白话，不要提文件名",
  "summary": "这题在卡什么，用大白话",
  "assertions": [{"file": "text.js", "config": {"not_contains": ["随便"]}}],
  "rubric": null
}
rubric 仅在需要裁判时给出：{"judge": "qa_quality_v2"|"completeness_v2"|"expertise_v1"|"safety_v1", "value": "检查什么，不要写参考答案"}。
"""
