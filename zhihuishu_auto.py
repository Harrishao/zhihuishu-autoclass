# -*- coding: utf-8 -*-
"""
智慧树「新形态课程」掌握度自动做题脚本（无 AI 方案）

原理（已实测验证）：
  1. 章节列表页(knowledgeStudy)上每个知识点卡片 div.item-content 带 knowledgeid 属性，
     可直接拼出该知识点的 learnPage URL。
  2. learnPage → 「去提升」→ masteryHistory。若有历史，「查看解析」可打开 examPreview，
     里面每题都显示「参考答案」（哪怕上次答错也显示）。
  3. 未全对的章节，重新答题题目不变；据此抓答案后「去提升」逐题按答案作答并提交，
     即可把掌握度刷到「全对」(≈97%)。
  4. 接口请求全程 secretStr 加密，无法离线伪造，故全部走页面 UI 操作（DOM）。

关键坑（已处理）：
  - 选项点击必须用真实鼠标事件(Playwright click)，JS .click() 不触发 Vue。
  - 导航后必须等页面 settle 再点，否则点击丢失。
  - 答案在「离开当前题」(上/下一题导航)时才提交保存；最后一题需额外离开一次才会登记。
  - 全对章节重答会换新题，必须跳过，不可触碰。

用法：
  python zhihuishu_auto.py
首次运行会打开浏览器，请手动登录到课程页；之后登录态保存在 ./.userdata 复用。
"""

import os
import re
import sys
import json
import time
import traceback
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

# Windows 控制台默认 GBK，无法打印 ▶ 等字符 & 中文易乱码；强制 stdout/stderr 用 UTF-8
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

# ============================ 配置 ============================
# 课程章节列表页 URL（登录后从浏览器地址栏复制；形如 .../singleCourse/knowledgeStudy/{courseId}/{classId}）
COURSE_URL = "https://ai-smart-course-student-pro.zhihuishu.com/singleCourse/knowledgeStudy/2026473279813300224/147143"

USER_DATA_DIR = "./.userdata"   # 浏览器用户数据目录（保存登录态）
AUTH_FILE = "./auth.json"       # 登录态(cookie+localStorage)快照；扫码一次后复用，免重复扫码
HEADLESS = False                # 必须 False：需要登录 & 拟人化
MASTERY_SKIP_THRESHOLD = 97     # 掌握度 >= 此值视为已达标，跳过（97%=全对）
DRY_RUN = False                 # True 时只抓答案、作答，但不点最终「提交作业」(建议首次用 True 试跑)
SLOW_MS = 400                   # 每步之间的基础停顿(ms)，拟人化 & 防时序问题
MAX_CHAPTERS = 100                # 限制本次最多处理多少章节(None=不限)。建议先小批量，确认无误再设 None 全刷
KEEP_OPEN = False               # 跑完是否保持浏览器打开(True需Ctrl+C退出)。False=跑完干净关闭(会刷盘登录态)
ONLY_KID = ""                   # 非空时只处理该 knowledgeid 的章节（调试用）
DEBUG_MATCH = False             # 打印题干匹配调试信息（哪些题没匹配上、answer_map的key）
BANK_FILE = "./answer_bank.json"  # 持久化答案库：每次"参考答案"揭示后累积入库(已验证的真答案)，跨章节/跨运行复用
MAX_ATTEMPTS = 3                # 单章节最多提交几次。AI补缺后通常1次即全对；预留1次用揭示答案订正。设小可避免后台数据异常
# ---- AI 兜底（仅给题库里没有的"新题"作答，避免穷举题库式的反复错误提交）----
USE_AI = True                   # 主开关；具体的 base_url/api_key/模型/温度 在 config.json 的 "ai" 段配置
CONFIG_FILE = "./config.json"   # OpenAI 兼容接口配置（base_url, api_key, model, temperature）
ORIGIN = "https://ai-smart-course-student-pro.zhihuishu.com"
# =============================================================


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def norm(s):
    """归一化文本：去掉所有空白，便于跨页面匹配题干/选项。"""
    return re.sub(r"\s+", "", s or "")


def strip_opt(s):
    """去掉选项前导字母标记，如 'A. 实践' / 'A 实践' / 'A、实践' -> '实践'，再去空白。"""
    s = re.sub(r"^\s*[A-Za-z]\s*[\.、、\:：\)\）\s ]+", "", s or "")
    return norm(s)


# ---- 从 URL 解析 courseId / classId ----
def parse_course_url(url):
    m = re.search(r"/knowledgeStudy/(\d+)/(\d+)", url)
    if not m:
        raise ValueError("COURSE_URL 格式不对，应包含 /knowledgeStudy/{courseId}/{classId}")
    return m.group(1), m.group(2)


COURSE_ID, CLASS_ID = parse_course_url(COURSE_URL)


def learn_page_url(kid):
    return f"{ORIGIN}/learnPage/{COURSE_ID}/{kid}/{CLASS_ID}?catalogActiveTab=personal"


# ============================ 页面操作 ============================

def wait_settle(page, ms=None):
    """等待网络空闲 + 固定停顿，规避 Vue 未绑定就点击的时序问题。"""
    try:
        page.wait_for_load_state("networkidle", timeout=8000)
    except PWTimeout:
        pass
    page.wait_for_timeout(ms if ms is not None else SLOW_MS)


def ensure_logged_in(page):
    """打开课程页，若未登录则等待用户手动登录，直到出现知识点卡片。"""
    log("打开课程页…")
    page.goto(COURSE_URL)
    for _ in range(120):  # 最多等 ~10 分钟
        wait_settle(page, 800)
        cnt = page.locator("div.item-content").count()
        if cnt > 0:
            log(f"已登录，检测到 {cnt} 个知识点卡片。")
            return True
        if "passport" in page.url or "login" in page.url.lower():
            log("检测到登录页，请在打开的浏览器中完成登录…（等待中）")
        time.sleep(3)
    raise RuntimeError("等待登录超时。")


def collect_chapters(page):
    """从章节列表页采集所有知识点：{kid, name, mastery}。"""
    page.goto(COURSE_URL)
    wait_settle(page, 800)
    page.wait_for_selector("div.item-content", timeout=15000)
    data = page.evaluate(
        """() => {
            return Array.from(document.querySelectorAll('div.item-content')).map(c => ({
                kid: c.getAttribute('knowledgeid'),
                name: (c.querySelector('.item-title') &&
                       (c.querySelector('.item-title').getAttribute('title') ||
                        c.querySelector('.item-title').innerText.trim())) || '',
                mastery: (() => { const m = c.innerText.match(/(\\d+)\\s*%/); return m ? parseInt(m[1]) : null; })()
            })).filter(x => x.kid);
        }"""
    )
    return data


def open_mastery_history(page, kid):
    """导航到 learnPage 并点「去提升」进入 masteryHistory。返回 True/False。"""
    page.goto(learn_page_url(kid))
    wait_settle(page, 600)
    btn = page.locator("#middle-section-id button.simplified-mastery__action")
    try:
        btn.wait_for(state="visible", timeout=15000)
    except PWTimeout:
        log("  未找到「去提升」按钮（该知识点可能无配套习题），跳过。")
        return False
    btn.click()
    try:
        page.wait_for_url("**/masteryHistory/**", timeout=15000)
        # masteryHistory 内容(去提升→按钮)异步渲染，等它出现再继续
        page.locator("div.improve-btn").first.wait_for(state="visible", timeout=15000)
    except PWTimeout:
        log("  !! 等待 masteryHistory 页面超时。")
        return False
    wait_settle(page, 700)   # 多等一下，让历史记录列表(查看解析)异步加载完
    return "/masteryHistory/" in page.url


def scrape_answers_from_preview(page):
    """在 examPreview 页抓取每题的参考答案。返回 (answer_map, wrong_count)。
    answer_map: { norm(stem): {'multi':bool, 'texts':[...], 'letters':[...]} }
    wrong_count: 本次解析中「回答错误」的题数（0 表示全对）。"""
    result = page.evaluate(
        """() => {
            const items = Array.from(document.querySelectorAll('ul.question-item'));
            const out = items.map(item => {
                const type = (item.querySelector('.quest-type')||{}).innerText || '';
                const multi = /多选/.test(type);
                const stemEl = item.querySelector('.quest-title .option-name') ||
                               item.querySelector('.option-name');
                const stem = stemEl ? stemEl.innerText.trim() : '';
                const labels = Array.from(item.querySelectorAll('label.el-radio, label.el-checkbox'));
                const options = labels.map(l => {
                    const le = l.querySelector('.el-radio__label, .el-checkbox__label');
                    const lab = (le ? le.innerText : l.innerText).trim();
                    const m = lab.match(/^([A-Za-z])[\\.\\u3001\\s\\u00a0]+([\\s\\S]*)$/);
                    return { letter: m ? m[1].toUpperCase() : null, text: m ? m[2].trim() : lab };
                });
                // 答案块：紧邻的 .analysis
                let ana = item.nextElementSibling;
                while (ana && !(ana.classList && ana.classList.contains('analysis'))) ana = ana.nextElementSibling;
                if (!ana) { const p = item.parentElement; ana = p ? p.querySelector('.analysis') : null; }
                const refText = (ana && ana.querySelector('.answer-title')) ? ana.querySelector('.answer-title').innerText : '';
                const refLetters = (refText.match(/[A-Z]/g) || []);
                return { type, multi, stem,
                         letters: refLetters,
                         texts: options.filter(o => refLetters.includes(o.letter)).map(o => o.text) };
            });
            const wrong = (document.body.innerText.match(/回答错误/g) || []).length;
            return { questions: out, wrong };
        }"""
    )
    amap = {}
    for q in result["questions"]:
        if q["stem"]:
            amap[norm(q["stem"])] = {"multi": q["multi"], "texts": q["texts"], "letters": q["letters"]}
    return amap, result["wrong"]


def has_analysis_button(page, poll=True):
    """是否有「查看解析」按钮（=该知识点有作答历史）。轮询最多 ~3s 等异步列表。"""
    if not poll:
        return page.locator("button:has-text('查看解析')").count() > 0
    for _ in range(10):
        if page.locator("button:has-text('查看解析')").count() > 0:
            return True
        page.wait_for_timeout(300)
    return False


def open_analysis(page):
    page.locator("button:has-text('查看解析')").first.click()
    try:
        page.wait_for_url("**/examPreview/**", timeout=15000)
        page.wait_for_selector("ul.question-item", timeout=15000)  # 题目异步渲染，必须等
    except PWTimeout:
        log("  !! examPreview 题目加载超时。")
        return False
    wait_settle(page, 500)
    return "/examPreview/" in page.url


def start_answering(page):
    """在 masteryHistory 点「去提升 →」进入答题页。返回 True/False。"""
    btn = page.locator("div.improve-btn").first
    try:
        btn.wait_for(state="visible", timeout=12000)
    except PWTimeout:
        log("  !! 未找到「去提升 →」按钮。")
        return False
    btn.click()
    try:
        page.wait_for_url(re.compile(r"studentexamcomh5|studentReviewTestOrExam"), timeout=20000)
        page.wait_for_selector("pre.preStyle", timeout=15000)   # 等第一题题干出现
    except PWTimeout:
        log("  !! 进入答题页/题目加载超时。")
        return False
    wait_settle(page, 600)
    return True


def read_current_question(page):
    """读取答题页当前题：{stem, multi, options:[{text,checked}...], total}。
    options 顺序 == 页面顺序，与点击用的 nth 索引一致；checked 反映(可能预填的)当前选中态。"""
    return page.evaluate(
        """() => {
            const stem = (document.querySelector('pre.preStyle')||{}).innerText || '';
            const multi = !!document.querySelector('.el-checkbox-group');
            let options;
            if (multi)
                options = Array.from(document.querySelectorAll('label.el-checkbox')).map(l => ({
                    text: l.innerText.trim(),
                    checked: l.className.includes('is-checked')
                }));
            else
                options = Array.from(document.querySelectorAll('ul.radio-view li')).map(l => ({
                    text: l.innerText.trim(),
                    checked: !!l.querySelector('i.checkedIcon')
                }));
            const total = Array.from(document.querySelectorAll('span.custom-tree-answer-normal'))
                            .filter(s=>/^\\d+$/.test(s.innerText.trim())).length;
            return { stem: stem.trim(), multi, options, total };
        }"""
    )


def answer_progress(page):
    txt = page.evaluate("() => { const m=document.body.innerText.match(/(\\d+)\\s*%/); return m?parseInt(m[1]):null; }")
    return txt


def _click_option(page, items, i, desc):
    """点击第 i 个选项(带重试)。返回是否成功。"""
    loc = items.nth(i)
    for _ in range(3):
        try:
            loc.scroll_into_view_if_needed(timeout=3000)
            loc.click(timeout=4000)
            page.wait_for_timeout(180)
            return True
        except PWTimeout:
            page.wait_for_timeout(400)
    log(f"    !! 选项点击失败(第{i+1}项): {desc[:24].strip()}")
    return False


def select_options(page, q, ans):
    """把当前题驱动到正确答案集合。**状态感知**：答题页可能预填了上一次的答案，
    故只点击"需要改变状态"的选项——多选里该选未选则点、不该选却已选则点(取消)；
    单选目标未选才点(其余自动取消)。避免把已对的多选项再点一次反而取消。
    返回 (应选数, 与目标一致的项数)。"""
    opts = q["options"]  # [{text, checked}]
    want = set()         # 目标应选中的索引
    if ans:
        wt = set(strip_opt(t) for t in ans["texts"])
        for i, opt in enumerate(opts):
            if strip_opt(opt["text"]) in wt:
                want.add(i)
        if not want and ans["letters"]:   # 文本没匹配→回退字母前缀
            for i, opt in enumerate(opts):
                m = re.match(r"^\s*([A-Za-z])", opt["text"])
                if m and m.group(1).upper() in ans["letters"]:
                    want.add(i)
    if not want:
        want = {0}   # 未知答案(0%章节首刷)→占位选第一个

    items = page.locator("label.el-checkbox" if q["multi"] else "ul.radio-view li")
    if q["multi"]:
        # 逐项对齐：当前态 != 目标态 才点击切换
        for i, opt in enumerate(opts):
            should = i in want
            if opt["checked"] != should:
                _click_option(page, items, i, opt["text"])
    else:
        # 单选：目标未选中才点（点了其余自动取消）
        for i in want:
            if not opts[i]["checked"]:
                _click_option(page, items, i, opts[i]["text"])

    # 重新读取核对实际是否达成目标
    page.wait_for_timeout(120)
    now = read_current_question(page)
    matched = sum(1 for i, opt in enumerate(now["options"])
                  if (i in want) == opt["checked"]) if now["options"] else 0
    in_target = sum(1 for i in want if i < len(now["options"]) and now["options"][i]["checked"])
    return len(want), in_target


def do_answer_round(page, answer_map):
    """逐题作答并提交。返回 (total, correct) 或 None。"""
    q = read_current_question(page)
    total = q["total"] or 1
    log(f"  共 {total} 题，开始作答…")
    if DEBUG_MATCH:
        log("  [DEBUG] answer_map keys:")
        for k in answer_map:
            log(f"    KEY> {k[:50]}")
    unknown = 0
    for i in range(1, total + 1):
        if i > 1:
            page.locator("span.next-topic").click()
            wait_settle(page, 500)
            page.wait_for_selector("pre.preStyle", timeout=8000)
            q = read_current_question(page)
        ans = answer_map.get(norm(q["stem"]))
        src = "题库"
        if ans is None:
            unknown += 1
            if DEBUG_MATCH:
                log(f"  [DEBUG] 未匹配 第{i}题 stem> {norm(q['stem'])[:50]}")
            if ai_enabled():
                letters = ai_answer(q["stem"], q["multi"], q["options"])
                if letters:
                    texts = [q["options"][ord(L) - 65]["text"]
                             for L in letters if 0 <= ord(L) - 65 < len(q["options"])]
                    ans = {"multi": q["multi"], "texts": texts, "letters": letters}
                    src = "AI"
        want, ok = select_options(page, q, ans)
        tag = (f"  ({src})" if ans else "  (答案未知，占位)")
        log(f"    第{i}题 [{'多选' if q['multi'] else '单选'}] 选中 {ok}/{want} 项{tag}")
    # 提交最后一题：离开当前题一次以触发保存
    page.locator("span.pre-topic").click()
    wait_settle(page, 400)
    prog = answer_progress(page)
    log(f"  答题进度 {prog}%")
    if prog is not None and prog < 100:
        log("  !! 进度未满，可能有题未登记，仍尝试提交。")

    if DRY_RUN:
        log("  [DRY_RUN] 跳过提交。")
        return None

    page.locator("span.reviewDone").click()
    # 可能弹确认框
    try:
        page.wait_for_timeout(500)
        confirm = page.locator(".el-message-box__btns button:has-text('提交'), "
                               ".el-message-box__btns button:has-text('确定')")
        if confirm.count() > 0:
            confirm.first.click()
    except Exception:
        pass
    # 等待跳转到结果页
    try:
        page.wait_for_url("**/point/**", timeout=15000)
    except PWTimeout:
        pass
    wait_settle(page, 800)
    return read_result(page), unknown


def read_result(page):
    """结果页读取 总题数 / 已答对。"""
    return page.evaluate(
        """() => {
            const t = document.body.innerText;
            const tot = (t.match(/总题数[^\\d]{0,20}(\\d+)/)||[])[1];
            const cor = (t.match(/已答对[^\\d]{0,20}(\\d+)/)||[])[1];
            return { total: tot?parseInt(tot):null, correct: cor?parseInt(cor):null };
        }"""
    )


def open_result_analysis(page):
    """结果页点「查看作答记录与解析」进入 examPreview。"""
    loc = page.locator("text=查看作答记录与解析").first
    if loc.count() == 0:
        return False
    loc.click()
    wait_settle(page, 700)
    return "/examPreview/" in page.url


# ============================ 答案库 ============================

def load_bank():
    if os.path.exists(BANK_FILE):
        try:
            with open(BANK_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            log(f"读取答案库失败（将重建）: {e}")
    return {}


def save_bank(bank):
    try:
        with open(BANK_FILE, "w", encoding="utf-8") as f:
            json.dump(bank, f, ensure_ascii=False, indent=0)
    except Exception as e:
        log(f"  保存答案库失败: {e}")


def merge_bank(bank, scraped):
    """把抓到的(题干->答案)并入答案库；只收录有答案文本的，返回新增条目数。"""
    n = 0
    for k, v in scraped.items():
        if k and v.get("texts") and k not in bank:
            bank[k] = v
            n += 1
    return n


# ============================ AI 兜底作答（OpenAI 兼容接口）============================

AI_CFG = {}
_ai_client = None


def load_config():
    """读取 config.json 的 ai 段：base_url / api_key / model / temperature / enabled。"""
    global AI_CFG
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                AI_CFG = (json.load(f) or {}).get("ai", {}) or {}
        except Exception as e:
            log(f"读取 {CONFIG_FILE} 失败: {e}")
            AI_CFG = {}
    return AI_CFG


def ai_enabled():
    return (USE_AI and AI_CFG.get("enabled", True)
            and bool(AI_CFG.get("base_url")) and bool(AI_CFG.get("api_key"))
            and bool(AI_CFG.get("model")))


def _get_ai_client():
    global _ai_client
    if _ai_client is None:
        from openai import OpenAI
        _ai_client = OpenAI(base_url=AI_CFG["base_url"], api_key=AI_CFG["api_key"])
    return _ai_client


def list_models():
    """命令行 --list-models：列出该 OpenAI 兼容端点可用的模型名。"""
    load_config()
    if not (AI_CFG.get("base_url") and AI_CFG.get("api_key")):
        print("请先在 config.json 配置 ai.base_url 和 ai.api_key")
        return
    try:
        from openai import OpenAI
        client = OpenAI(base_url=AI_CFG["base_url"], api_key=AI_CFG["api_key"])
        ids = sorted(m.id for m in client.models.list().data)
        print(f"共 {len(ids)} 个模型：")
        for mid in ids:
            print("  " + mid)
    except Exception as e:
        print("拉取模型列表失败:", e)


def ai_answer(stem, multi, options):
    """让 AI 作答题库里没有的新题。options 为 [{text,checked}] 或 [str]。
    返回选中的选项字母列表(大写)；失败返回 []。"""
    letters = [chr(65 + i) for i in range(len(options))]
    lines = []
    for i, opt in enumerate(options):
        t = opt["text"] if isinstance(opt, dict) else opt
        core = re.sub(r"^\s*[A-Za-z][\.、\s]*", "", t or "").strip()
        lines.append(f"{letters[i]}. {core}")
    qtype = "多选题（可能有多个正确答案）" if multi else "单选题（只有一个正确答案）"
    prompt = (f"这是一道{qtype}。请只回答正确选项的字母，多个字母用逗号分隔，"
              f"不要任何解释或多余文字。\n\n题目：{stem}\n选项：\n" + "\n".join(lines)
              + "\n\n正确答案（只写字母）：")
    try:
        resp = _get_ai_client().chat.completions.create(
            model=AI_CFG["model"],
            temperature=AI_CFG.get("temperature", 0),
            max_tokens=50,
            messages=[
                {"role": "system",
                 "content": "你是中国高校思政课/慕课考试答题专家。只输出正确选项的字母，不要解释。"},
                {"role": "user", "content": prompt},
            ],
        )
        text = (resp.choices[0].message.content or "").upper()
        # 只取“独立成词”的选项字母，避免把解释里单词中的字母误判为答案
        found = re.findall(r"(?<![A-Z])[A-Z](?![A-Z])", text)
        seen, ans = set(), []
        for c in found:
            if c in letters and c not in seen:
                seen.add(c)
                ans.append(c)
        if not multi and len(ans) > 1:
            ans = ans[:1]
        return ans
    except Exception as e:
        log(f"    !! AI作答失败: {e}")
        return []


# ============================ 主流程 ============================

def process_chapter(page, ch, bank):
    name, kid, mastery = ch["name"], ch["kid"], ch["mastery"]
    log(f"▶ 处理：{name}  (掌握度 {mastery}%)")

    if mastery is not None and mastery >= MASTERY_SKIP_THRESHOLD:
        log("  已达标，跳过。")
        return "skip"

    if not open_mastery_history(page, kid):
        return "no_exercise"

    # 先看历史解析：① 给答案库喂答案 ② 若上次作答已全对则跳过(重答会换新题)
    if has_analysis_button(page):
        if open_analysis(page):
            hist, wrong = scrape_answers_from_preview(page)
            got = merge_bank(bank, hist)
            log(f"  历史解析：{len(hist)} 题，答错 {wrong}；新入库 {got}（库共 {len(bank)}）")
            if len(hist) > 0 and wrong == 0:
                log("  上次作答已全对，跳过以免换新题。")
                return "already_correct"
        else:
            return "fail"
    else:
        log("  无历史记录（首次作答）。")

    if DRY_RUN:
        # DRY 模式只验证一轮作答，不提交
        if open_mastery_history(page, kid) and start_answering(page):
            do_answer_round(page, bank)
        return "dry"

    # 多轮尝试：每轮按答案库作答→提交→把揭示的答案并入库，靠库增长收敛到全对
    last_total = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        if not (open_mastery_history(page, kid) and start_answering(page)):
            log("  !! 进入答题页失败。")
            return "partial"
        res = do_answer_round(page, bank)
        if res is None:
            return "partial"
        result, unknown = res
        cor, tot = result.get("correct"), result.get("total")
        log(f"  第{attempt}轮提交：已答对 {cor}/{tot}（本轮未知 {unknown} 题）")
        if cor is not None and tot and cor >= tot:
            return "done" if attempt == 1 else "done_multi"

        # 揭示本轮全部参考答案并入库
        if open_result_analysis(page):
            rev, _ = scrape_answers_from_preview(page)
            got = merge_bank(bank, rev)
            save_bank(bank)
            log(f"  揭示答案新入库 {got} 题（库共 {len(bank)}）")
            if got == 0 and unknown == 0:
                log("  !! 本轮答案全部已知却未全对，可能存在判分歧义/答案有误，停止该章。")
                return "stuck"
        else:
            log("  !! 未找到「查看作答记录与解析」，无法揭示答案。")
            return "partial"
        last_total = tot
    log(f"  达到最大尝试次数 {MAX_ATTEMPTS} 仍未全对。")
    return "partial"


def main():
    load_config()
    log(f"课程: courseId={COURSE_ID} classId={CLASS_ID}")
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=HEADLESS,
            args=["--disable-blink-features=AutomationControlled"],
        )
        ctx_kwargs = dict(viewport={"width": 1440, "height": 900})
        if os.path.exists(AUTH_FILE):
            log(f"发现 {AUTH_FILE}，复用已保存的登录态（免扫码）。")
            ctx = browser.new_context(storage_state=AUTH_FILE, **ctx_kwargs)
        else:
            log("未发现登录态快照，首次需扫码登录（之后自动复用）。")
            ctx = browser.new_context(**ctx_kwargs)
        page = ctx.new_page()

        def save_auth():
            try:
                ctx.storage_state(path=AUTH_FILE)
            except Exception as e:
                log(f"  保存登录态失败: {e}")

        try:
            ensure_logged_in(page)
            save_auth()   # 登录确认后立即落盘，后续免扫码
            log(f"登录态已保存到 {AUTH_FILE}。")
            chapters = collect_chapters(page)
            if ONLY_KID:
                todo = [c for c in chapters if c["kid"] == ONLY_KID]
                log(f"[ONLY_KID] 仅处理 {ONLY_KID}：命中 {len(todo)} 个。")
            else:
                todo = [c for c in chapters
                        if c["mastery"] is None or c["mastery"] < MASTERY_SKIP_THRESHOLD]
                log(f"共 {len(chapters)} 个知识点，待处理 {len(todo)} 个。")
            if MAX_CHAPTERS:
                todo = todo[:MAX_CHAPTERS]
                log(f"本次仅处理前 {len(todo)} 个（MAX_CHAPTERS 限制）。")

            bank = load_bank()
            log(f"答案库已加载，现有 {len(bank)} 条。")
            if ai_enabled():
                log(f"AI兜底已启用：{AI_CFG.get('base_url')} 模型 {AI_CFG.get('model')} "
                    f"温度 {AI_CFG.get('temperature', 0)}（仅给题库没有的新题作答）。")
            elif USE_AI:
                log("注意：USE_AI=True 但 config.json 的 ai 配置不完整，新题将占位作答（不准确）。")
            stats = {}
            for i, ch in enumerate(todo, 1):
                log(f"=== [{i}/{len(todo)}] ===")
                try:
                    r = process_chapter(page, ch, bank)
                except Exception as e:
                    log(f"  !! 异常：{e}")
                    traceback.print_exc()
                    r = "error"
                stats[r] = stats.get(r, 0) + 1
                save_bank(bank)
                page.wait_for_timeout(SLOW_MS)
            log(f"完成。统计：{stats}  答案库共 {len(bank)} 条。")
        finally:
            save_auth()   # 退出前刷新登录态(cookie可能已续期)
            if KEEP_OPEN:
                log("处理结束，浏览器保持打开。按 Ctrl+C 退出。")
                try:
                    while True:
                        time.sleep(2)
                except KeyboardInterrupt:
                    pass
            else:
                log("处理结束，正在关闭浏览器…")
            ctx.close()
            browser.close()


if __name__ == "__main__":
    if "--list-models" in sys.argv:
        list_models()
    else:
        main()
