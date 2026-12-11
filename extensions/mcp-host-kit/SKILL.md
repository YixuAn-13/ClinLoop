---
name: clinloop-followup
description: Follow a synthetic ClinLoop task from its original plan to lab result and clinician response using only scoped MCP reads.
---

# 循程合成病例调查

1. 确认合成病例的 `patient_id`、`encounter_id` 和带时区的 `as_of`。用 `get_patient_snapshot` 确认就诊范围。
2. 用 `get_labs` 读结果。用户指定检查时，传匹配的 `item_key`。记录结果的 `event_id` 和 `payload_ref`。
3. 用 `get_progress_notes` 和该结果的 `result_event_id` 核对医生响应。追溯医嘱和标本采集时调用 `get_orders`。确需查询会诊时调用 `get_consults`。每次使用相同的患者、就诊和时间边界。
4. 按查房意图、结果、医生响应排列证据。每条事实附原始 `event_id`。查空时写明在当前范围未找到记录。查询失败时保留错误信息，供人工复核。

本扩展用于合成病例的只读取证。由医生在工作台完成结果确认与交接封存。
