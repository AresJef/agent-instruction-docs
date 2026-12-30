# agent-instruction-docs

面向前沿推理模型（Claude 4.6+、GPT-5.x/6.x Codex、Gemini 3.1/4）的 AI 指令文件起草、重构、跨层拆分与体检 Skill，覆盖 `SOUL.md`、`AGENTS.md`（含 `CLAUDE.md` / `GEMINI.md` / `.claude/rules/*.md`）与 `SKILL.md`。

与面向人类读者的软件文档写作互补，本 Skill 专注“写给 AI Agent 执行的指令文件”，不用于普通业务代码开发或人类 README/API 教程。

## 目录结构（1 仓 1 Skill + 3 份按需参考 + 分流脚本）

- [SKILL.md](SKILL.md)：以「硬外框，活内核」和「默认不加，无核心影响不加，已有就删」统领 7 条共用原则，按层单选参考，按需拆分与加载，涵盖 4 类任务分流、人工三查与 4 项自证回执。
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
使用 $agent-instruction-docs，将 AGENTS.md 中的数据库迁移细则移入独立的 SKILL.md。源层保留权限与失败边界，原流程处仅留 1 行条件指针。分别对两端跑体检。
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

说明：脚本只做确定性结构检查与启发式筛查。链接与配套校验在 `--type skill` 下限于包内，`--type agents` 在 `.claude/rules/` 或 Git 仓库内可放宽至仓根。无核心影响默认不加、四类膨胀源（赘语、伪协议字段、复读、过时兼容壳与死绑措辞的校验）、按需拆屉的接缝、框核冲突、防空话与打卡反例等语境判断交由 `SKILL.md` 人工三查，不写入脚本正则。发版前建议用完整 YAML 解析器（如 `ruby -ryaml`）复核 `SKILL.md` 头部与 `agents/openai.yaml`。本 Skill 不授予修改生产环境或对外发布的权限。
