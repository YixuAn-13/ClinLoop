import { Plug, Terminal } from 'lucide-react';

const MCP_TOOLS = [
  { name: 'get_patient_snapshot', desc: '确认合成患者与就诊作用域' },
  { name: 'get_recent_events', desc: '读取窗口内原始临床事件时间线' },
  { name: 'get_orders', desc: '按标本/事项读取医嘱与标本采集执行记录' },
  { name: 'get_labs', desc: '按就诊与标本读取检验结果（如血培养/药敏）' },
  { name: 'get_consults', desc: '读取同次就诊会诊记录' },
  { name: 'get_progress_notes', desc: '核对医生病程响应与结果确认记录' },
  { name: 'get_handoff', desc: '读取交班检查点快照事件' },
  { name: 'get_patient_evidence', desc: '读取受限患者自述证据记录' },
];

const MCP_JSON = `{
  "mcpServers": {
    "clinloop-readonly": {
      "type": "http",
      "url": "http://127.0.0.1:8001/mcp"
    }
  }
}`;

export function McpExtensionSection() {
  return (
    <section id="mcp-extension" className="sc-section">
      <div className="sc-section-head">
        <p className="eyebrow">OPEN-SOURCE AGENT HOST EXTENSION</p>
        <h2>官方 MCP 只读工具服务与开源宿主扩展包</h2>
        <p>
          基于官方 Python MCP SDK（<code>mcp==2.3.0</code>）提供 Streamable HTTP
          独立服务，打包为 <code>extensions/mcp-host-kit/</code>，可直接挂载至
          Claude Code、Codex 或官方 MCP Inspector 进行只读临床取证。
        </p>
      </div>

      <div className="sc-mcp-layout">
        <div className="sc-mcp-left">
          <h3>
            <Plug size={16} /> 8 个白名单只读临床工具（严禁写入与封存）
          </h3>
          <ul className="sc-tool-list">
            {MCP_TOOLS.map((tool) => (
              <li key={tool.name}>
                <code>{tool.name}</code>
                <span>{tool.desc}</span>
              </li>
            ))}
          </ul>
          <h3 className="sc-sub-title">
            <Terminal size={16} /> 外部开源宿主挂载配置（.mcp.json）
          </h3>
          <pre className="raw-record">{MCP_JSON}</pre>
        </div>

        <div className="sc-mcp-gallery">
          <figure className="sc-shot-card">
            <img
              src="/showcase/inspector-tools.png"
              alt="MCP Inspector 加载 ClinLoop 8 个只读临床工具实跑截图"
              loading="lazy"
            />
            <figcaption>
              <strong>实跑证据 1：</strong>官方 MCP Inspector 成功握手并列出全部
              8 个只读临床工具。
            </figcaption>
          </figure>
          <figure className="sc-shot-card">
            <img
              src="/showcase/inspector-blood-culture.png"
              alt="MCP Inspector 调用 get_labs 查询合成患者 P-1001 血培养结果 EVT-1002 截图"
              loading="lazy"
            />
            <figcaption>
              <strong>实跑证据 2：</strong>外部宿主通过 <code>get_labs</code>{' '}
              作用域查询返回合成患者 <code>P-1001</code> 原始记录{' '}
              <code>EVT-1002</code>。
            </figcaption>
          </figure>
        </div>
      </div>
    </section>
  );
}
