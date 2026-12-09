# 循程 MCP 宿主扩展

让外部 Agent 或 MCP 客户端查询循程合成病例的原始记录。8 个工具共用同一套 MCP 服务和演示数据库。

## 启动和挂载

1. 在仓库根目录运行 `.\scripts\dev.ps1 install -Dev`，然后运行 `.\scripts\start_demo.ps1`。用演示控制推进到第 4 步。第 4 步可以查到结果与医嘱，第 5 步处理后可以同时查到医生响应。
2. Claude Code 可把本目录 [.mcp.json](.mcp.json) 中的连接项加入项目根目录的 `.mcp.json`。在 Codex CLI 可执行以下命令。自定义 MCP 端口时同步调整 URL。

   ```powershell
   codex mcp add clinloop-read-tools --url http://127.0.0.1:8001/mcp
   ```

3. 将 [SKILL.md](SKILL.md) 放进宿主的项目技能目录，Codex 使用 `.agents/skills/clinloop-followup/`，Claude Code 使用 `.claude/skills/clinloop-followup/`。
4. 在宿主中查询「用只读工具看合成患者 P-1001、就诊 ENC-2001 的血培养是否返回及医生是否确认，列出原始记录 ID」。以当前 UTC 时间作为 `as_of`。

## 独立复验

```powershell
.\.venv\Scripts\python.exe extensions/mcp-host-kit/verify_host_mcp.py --output extensions/mcp-host-kit/evidence/verify_host_mcp.json
npx @modelcontextprotocol/inspector --cli http://127.0.0.1:8001/mcp --method tools/list
```

协议验证脚本实际调用全部 8 个工具，并核对血培养、医嘱和标本采集事件。日志记录工具名、范围、查询状态和原始事件。MCP Inspector 也可以用 Streamable HTTP 链接同一个地址，直接从界面查看工具参数和返回内容。

[8 工具协议实跑记录](evidence/verify_host_mcp.json) · [Inspector 工具面板](evidence/inspector-tools.png) · [Inspector 血培养原始记录](evidence/inspector-blood-culture.png)

[Codex MCP 配置](https://developers.openai.com/learn/docs-mcp) · [Claude Code MCP 配置](https://code.claude.com/docs/en/mcp) · [MCP Inspector](https://github.com/modelcontextprotocol/inspector)
