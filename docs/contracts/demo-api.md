# 循程演示接口示例

启动后在 `http://127.0.0.1:8000/docs` 查看完整契约。基础路径为 `/api/v1`。案例使用医生 `DR-001` 和角色 `PHYSICIAN`，写入请求头与事件内的 `actor` 保持一致。

| 操作 | 请求 | 关注的返回值 |
| --- | --- | --- |
| 检查运行方式 | `GET /demo/status` | `{"enabled":true,"mode":"scripted","model":null}` |
| 接入查房 | `POST /events`，`NOTE_CREATED` | `202` 返回事件 ID，已接收仍需等待作业 |
| 检查等待 | `GET /worklist/waiting` | 列表包含患者、就诊、检查和原计划 |
| 发布结果 | `POST /events`，`LAB_RESULT_CREATED` | 同标本事件使事项就绪，重复事件 ID 返回 `409` |
| 查询结果提醒 | `GET /worklist` | `loop_id`、`result_event_id`、`result_evidence_id`、`next_item_key` |
| 确认结果 | `POST /events`，`PROGRESS_NOTE_CREATED` | 按下例提交关联，处理中保持 `PENDING` |
| 核对响应和失败 | `GET /events/{event_id}/processing` | 成功 `DONE`，失败 `FAILED` 并带 `last_error` |
| 回到原始证据 | `GET /evidence/{evidence_id}/source` | 实际 `event_id`、`payload_ref` 和原记录 |
| 检查恢复轨迹 | `GET /loops/{loop_id}/trace` | 触发事件、父运行和真实工具记录，模型提取另带 `model_calls` |
| 生成交接 | `POST /patients/P-1001/handoff/draft?encounter_id=ENC-2001` | `DRAFT`，包含关联事项和证据 |

被启用的合成演示允许下面的事件载荷。其他字段由 `ClinicalEvent` 契约统一定义，`event_time` 与 `source_time` 需使用带时区的实际事件时间。真实模型模式的 `followup_options` 来自该次就诊已登记的可选项。

```json
{
  "text": "今天复查血培养，结果出来后再决定下一步。",
  "followup_options": [
    {"item_key": "SPEC-3001:BLOOD_CULTURE", "label": "复查血培养"},
    {"item_key": "SPEC-3101:URINE_CULTURE", "label": "复查尿培养"}
  ]
}
```

医生确认并建立下一次等待。事项标识由当前待办读取，示例的 `loop_id` 需换成实际接口返回值。

```json
{
  "loop_id": "LOOP-1b50c6b43a0480f18454f162404f3f45",
  "acknowledges_event_id": "EVT-1002",
  "next_item_key": "SPEC-3001:SUSCEPTIBILITY",
  "text": "确认本次血培养结果，等待同一标本的药敏结果。"
}
```

如果对应的医生确认已经可见，结果调查结束后该事项不会留在待继续列表。没有匹配结果时继续等待。工具不可用、多个结果冲突以及操作过期在状态接口有各自的错误或诊断码，页面应在作业成功后重新读取事项再更新。
