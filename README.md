# 智慧树「新形态课程」掌握度自动做题

自动完成智慧树新版课程（`ai-smart-course-student-pro`）**掌握度**模块的配套习题，把未全对的章节刷到「全对」(≈97%)。**无需 AI / 题库**——答案直接取自页面自身的历史解析。

> 仅用于学习研究。请遵守所在学校与平台的规定，自负风险。

## 原理

未全对的章节"重新答题"题目不变，其历史解析页会显示每题「参考答案」。脚本据此：
`抓答案 → 重新答题按答案勾选 → 提交 → 全对`。全对章节会被自动跳过（重答会换新题）。

平台所有接口参数均加密(`secretStr`)，无法伪造请求，故全部走浏览器 UI 自动化。

## 安装

```bash
pip install -r requirements.txt
python -m playwright install chromium
```

## 使用

1. 打开 `zhihuishu_auto.py`，把 `COURSE_URL` 改成你的课程章节页地址
   （登录后浏览器地址栏里形如 `.../singleCourse/knowledgeStudy/{courseId}/{classId}`）。
2. 运行：
   ```bash
   python zhihuishu_auto.py
   ```
3. **首次运行**会弹出浏览器，请手动登录到课程页；登录态保存在 `./.userdata`，之后免登录。
4. 跑完按 `Ctrl+C` 退出（**务必正常退出**，否则登录态不会保存）。

## 配置项（脚本顶部）

| 变量 | 说明 |
|---|---|
| `COURSE_URL` | 课程章节列表页 URL（必改） |
| `DRY_RUN` | `True`=只抓答案并试填、**不提交**（安全试运行）；`False`=真正提交 |
| `MAX_CHAPTERS` | 本次最多处理几个章节（`None`=全部）。建议先设 `1` 试跑 |
| `MASTERY_SKIP_THRESHOLD` | 掌握度≥此值视为已达标跳过（默认 97） |
| `SLOW_MS` | 每步停顿(ms)，拟人化&防时序问题 |
| `HEADLESS` | 是否无头（需登录，保持 `False`） |
| `USE_AI` | AI 兜底主开关；细节在 `config.json` |
| `MAX_ATTEMPTS` | 单章节最多提交几次（默认 2，避免反复错误提交的异常数据） |

## AI 兜底（给题库里没有的新题作答）

答案库（已验证的"参考答案"）覆盖不到的**全新题目**，交给 AI 作答，从而**一次性填全、单次提交**，避免穷举题库式的反复错误提交。AI 答案只用于填空缺，**不会写入答案库**（库里永远是已验证的真答案，优先级最高）。

走 **OpenAI 兼容接口**，配置在 `config.json`：

```bash
cp config.example.json config.json   # 然后填入你的 base_url / api_key / model
python zhihuishu_auto.py --list-models   # 可选：列出该端点可用模型名
```

`config.json` 字段：

| 字段 | 说明 |
|---|---|
| `ai.enabled` | 是否启用 AI 兜底 |
| `ai.base_url` | OpenAI 兼容端点（形如 `https://gateway/v1`） |
| `ai.api_key` | 密钥（**勿提交 git**，已在 .gitignore） |
| `ai.model` | 模型名（用 `--list-models` 查询） |
| `ai.temperature` | 采样温度，做题严谨建议 `0` |

> 不配 `config.json` 也能用：纯题库模式下，遇到全新题会占位作答（不准），靠多轮揭示答案累积题库；配上 AI 则首次即可答对新题。

## 建议流程

先 `DRY_RUN=True, MAX_CHAPTERS=1` 跑一遍看日志（AI 是否正确作答新题、答案抓取是否正确）→ 再 `DRY_RUN=False, MAX_CHAPTERS=1` 验证一章真实提交 → 最后 `MAX_CHAPTERS=None` 批量。

## 已知边界

- **0% 从未作答的章节**：无历史答案；配了 AI 则首次即按 AI 答案作答，通常一次全对；未配 AI 则占位作答后靠揭示答案在第二轮订正。
- **题目并非固定**：同一章不同次作答可能抽到题库中不同子题，故需答案库累积 + AI 兜底覆盖新题。
- 反作弊：脚本已加停顿拟人化、单章提交次数封顶（`MAX_ATTEMPTS`）；如需更稳可调大 `SLOW_MS`。
