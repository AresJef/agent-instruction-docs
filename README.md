# agent-instruction-docs

面向前沿推理模型（Claude 4.6+、GPT-5.x/6.x Codex、Gemini 3.1/4）的 AI 指令文件起草、重构、跨层拆分与体检 Skill，覆盖 `SOUL.md`、`AGENTS.md`（含 `CLAUDE.md` / `GEMINI.md` / `.claude/rules/*.md`）与 `SKILL.md`。

与面向人类读者的软件文档写作互补，本 Skill 专注“写给 AI Agent 执行的指令文件”，不用于普通业务代码开发或人类 README/API 教程。

## 目录结构（1 仓 1 Skill + 3 份按需参考 + 分流脚本）

- [SKILL.md](SKILL.md)：紧凑主干（总纲「硬外框，活内核」与 7 条共用原则、单选路由表、4 类任务分流、人工三查三试、真 Gotchas 与 1 行宿主指针示例）。
- [references/soul-md.md](references/soul-md.md)：仅在处理 `SOUL.md` 时读取（`S1–S3` 原则、正反例与验收项）。
- [references/agents-md.md](references/agents-md.md)：仅在处理 `AGENTS.md`/`CLAUDE.md`/`GEMINI.md`/`.claude/rules/*.md` 时读取（`A1–A3` 原则、正反例与验收项）。
- [references/skill-md.md](references/skill-md.md)：仅在处理 `SKILL.md` 及配套包时读取（`K1–K3` 原则、正反例与验收项）。
- [scripts/audit_instructions.py](scripts/audit_instructions.py)：纯 Python 3.9+ 标准库离线体检脚本，按 `--type soul|agents|skill` 严格分流。
- [agents/openai.yaml](agents/openai.yaml)：可选 OpenAI 界面元数据。

## 安装与使用

将本目录按 `agent-instruction-docs` 放置于宿主支持的个人或全局 Skill 目录（保持 `SKILL.md` 位于目录根部），并在宿主中确认可被发现。

### 典型调用示例

```text
使用 $agent-instruction-docs，只读审查这个仓库的 AGENTS.md：指出冲突条款、可推断冗余与缺失的验证闭环，仅交诊断与最小修改建议，不改文件。
```

```text
使用 $agent-instruction-docs，将 AGENTS.md 里的数据库迁移长流程跨层拆分为独立 SKILL.md，源层仅保留 1 行条件指针，并两端分别跑体检。
```

### 离线体检脚本用法

```bash
# 安装目录与目标目录分离，使用实际安装路径调用脚本
TOOL="<skill-dir>/scripts/audit_instructions.py"

# 1. 审计既有文件（退出码：0=PASS/WARN，2=FAIL 或 --strict 下 WARN，1=参数/类型冲突/IO 错误）
python3 -B "$TOOL" --type agents /path/to/repo/AGENTS.md

# 2. 覆写前对候选内容做精确净变化对比（输出 JSON）
python3 -B "$TOOL" --type skill --stdin --before /path/to/SKILL.md --json /path/to/SKILL.md < /tmp/candidate-SKILL.md

# 3. 严格模式自检（含同包 agents/openai.yaml 结构与名称线索校验）
python3 -B "$TOOL" --type skill --strict /path/to/skill/SKILL.md
```

说明：脚本仅执行保守的确定性结构与启发式筛查（`--type skill` 严格限制链接与配套校验在 Skill 包目录内，`--type agents` 在 `.claude/rules/` 或 Git 仓库内放宽至同仓根目录；框核冲突、防空话与打卡反例等语境语义判断由 `SKILL.md` 人工三查负责，不写入脚本正则），发版前仍建议用完整 YAML 解析器（如 `ruby -ryaml`）对 `SKILL.md` 头部与 `agents/openai.yaml` 做严格复核；本 Skill 仅提供起草、审查与重构方法，不授予修改生产环境或对外发布的权限。
