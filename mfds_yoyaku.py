#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mfds_yoyaku.py —— みかど自動車学校(OBIC7 ﾓﾊﾞｲﾙ予約)半自动抢最早空位脚本

用途:用你自己的账号,定时轮询「MT普自二(普通自動二輪)」技能教习的可预约时段,
     一旦发现最早的空位,走到「确认预约」前一步停下,把时段信息打印出来,
     由你在终端手动输入 y 才提交最终预约(半自动)。

⚠️ 使用须知
  - 这是个人效率脚本,只操作你本人的账号。驾校预约系统的服务条款可能限制自动化/高频访问,
    请自行确认。脚本默认把轮询间隔设得较温和(90s + 抖动),不要把它调到秒级猛刷,
    既是礼貌,也降低账号被风控的风险。
  - 「选时限 → 确认页 → 提交」这几步是基于逆向出的框架机制实现的,但在编写时
    系统内无任何可约时段,未能实地验证。首次真的抢到空位时请盯着终端输出确认行为正确。
    若 SELECT/CONFIRM 行为异常,脚本会停下并把页面 dump 到 /tmp,你可以改回浏览器手动完成。

依赖:仅 Python3 标准库,无需 pip install。
运行:python3 mfds_yoyaku.py            # 持续轮询直到抢到(Ctrl-C 退出)
     python3 mfds_yoyaku.py --once     # 只查一次当前空位,不轮询
     python3 mfds_yoyaku.py --interval 120   # 自定义轮询间隔(秒)
"""

import urllib.request
import urllib.parse
import http.cookiejar
import re
import html as _h
import json
import time
import random
import sys
import os
import argparse
import datetime

# ───────────────────────── 配置 ─────────────────────────
# 敏感信息(账号/密码/入口令牌/Bark key)一律走环境变量或同目录 .env 文件,
# 绝不硬编码进源码——本仓库是公开的。复制 .env.example 为 .env 并填好即可。

def _load_dotenv():
    """极简 .env 加载器:读脚本同目录 .env,KEY=VALUE 注入环境(已存在则不覆盖)。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()

HOST = "https://mfds.obic7.obicnet.ne.jp"
# 「お気に入り登録用」书签里的稳定入口令牌(只把你带到登录页,不等于密码)
P_TOKEN = os.environ.get("MFDS_P_TOKEN", "")
ACCOUNT = os.environ.get("MFDS_ACCOUNT", "")      # 教習生NO(お客様番号)
PASSWORD = os.environ.get("MFDS_PASSWORD", "")    # パスワード
LESSON_INDEX = int(os.environ.get("MFDS_LESSON_INDEX", "0"))   # 0=MT普自二;1=MT普二AT
WEEKS_TO_SCAN = int(os.environ.get("MFDS_WEEKS", "2"))         # 可预约窗口约 2 周
DEFAULT_INTERVAL = int(os.environ.get("MFDS_INTERVAL", "90"))  # 轮询间隔(秒)+0~20s抖动
AUTO_CONFIRM = os.environ.get("MFDS_AUTO_CONFIRM", "0") == "1"  # 1=全自动下单(谨慎)

# Bark 推送(iOS)。留空则关闭推送。只填到 key 为止(如 https://api.day.app/XXXX)。
BARK_BASE = os.environ.get("BARK_BASE", "")
BARK_SOUND = os.environ.get("BARK_SOUND", "alarm")    # 提示音;留空用默认
BARK_GROUP = os.environ.get("BARK_GROUP", "教習予約")  # 通知分组

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# 视为「无空位」的徽章符号(×)。其它任何徽章都按「可能有空位」处理。
FULL_MARK = "×"
# ────────────────────────────────────────────────────────


def log(msg):
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def bark_push(title, body, level=None):
    """推送到 Bark。失败只记日志、不影响主流程。"""
    if not BARK_BASE:
        return
    url = "%s/%s/%s" % (BARK_BASE.rstrip("/"),
                        urllib.parse.quote(title, safe=""),
                        urllib.parse.quote(body, safe=""))
    params = {}
    if BARK_GROUP:
        params["group"] = BARK_GROUP
    if BARK_SOUND:
        params["sound"] = BARK_SOUND
    if level:                      # 'timeSensitive' / 'active' / 'critical' 等
        params["level"] = level
    if params:
        url += "?" + urllib.parse.urlencode(params)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            ok = (r.status == 200)
        log("  Bark 推送已发送" if ok else "  Bark 推送返回非 200")
    except Exception as e:
        log(f"  Bark 推送失败(忽略):{e}")


class Session:
    """封装一次完整的浏览会话(每次轮询都新建一个,因为 Navigate 每次现铸会话)。"""

    def __init__(self):
        self.cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cj))
        self.op.addheaders = [("User-Agent", UA)]
        self.base = HOST + "/ZADMbl"
        self.wg = None

    def _read(self, rq):
        r = self.op.open(rq, timeout=40)
        return r.geturl(), r.read().decode("utf-8", "replace")

    def get(self, url, ref=None):
        rq = urllib.request.Request(url)
        if ref:
            rq.add_header("Referer", ref)
        return self._read(rq)

    def post(self, url, data, ref=None):
        rq = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode())
        rq.add_header("Content-Type", "application/x-www-form-urlencoded")
        if ref:
            rq.add_header("Referer", ref)
        return self._read(rq)

    # ── 表单辅助 ──
    @staticmethod
    def hid(html_text, name):
        m = (re.search(r'name="%s"[^>]*value="([^"]*)"' % re.escape(name), html_text)
             or re.search(r'value="([^"]*)"[^>]*name="%s"' % re.escape(name), html_text))
        return _h.unescape(m.group(1)) if m else ""

    def vs(self, html_text):
        return {k: self.hid(html_text, k)
                for k in ("__VIEWSTATE", "__VIEWSTATEGENERATOR", "__EVENTVALIDATION")}

    # ── 流程步骤 ──
    def login_to_timeslot(self):
        """换票 → 登录 → 菜单 → 选教习对象 → 到达「時限選択」页。返回 (url, html)。"""
        nav = HOST + "/EGWWeb30/Api/Access/Navigate?p=" + urllib.parse.quote(P_TOKEN, safe="")
        mf_url, _ = self.get(nav)
        m = re.search(r'wg=([0-9a-f]+)', mf_url)
        if not m:
            raise RuntimeError("Navigate 未拿到 wg,入口令牌可能失效")
        self.wg = m.group(1)

        login_url = "%s/Common/ZAD00YI200_Login.aspx?wg=%s" % (self.base, self.wg)
        _, lh = self.get(login_url, ref=mf_url)

        d = self.vs(lh)
        d.update({
            "__LASTFOCUS": "", "ctl00$ctl03": "",
            "_x0_value": self.hid(lh, "_x0_value"), "messageArea_messages": "",
            "ctl00$MessageUpper$txtKyoushuuseiNO": ACCOUNT,
            "ctl00$MessageUpper$txtPassword": PASSWORD,
            "ctl00$Contents$btnAuthentication": "ログイン",
        })
        _, r1 = self.post(login_url, d, ref=login_url)
        ai = self.hid(r1, "ai")
        if not ai:
            raise RuntimeError("登录失败:账号或密码可能不对(未拿到 ai 跳板令牌)")
        # 跟随 "Login now" 跳板 → 菜单
        menu_url, mh = self.post(login_url, {"sb": "", "ai": ai}, ref=login_url)
        if "Menu" not in menu_url:
            raise RuntimeError("登录跳板异常,未进入菜单页")

        # 点「教習予約」
        md = self.vs(mh)
        md.update({
            "__EVENTTARGET": "", "__EVENTARGUMENT": "", "__LASTFOCUS": "",
            "ctl00$MessageUpper$btnMenu_Kyoushuuyoyaku": "教習予約",
        })
        bu, bh = self.post(menu_url, md, ref=menu_url)
        if "予約対象選択" not in bh:
            raise RuntimeError("未进入「予約対象選択」页")

        # 选教习对象(MT普自二 = LESSON_INDEX)
        cu, ch = self._select_listview(bu, bh, "lst", LESSON_INDEX)
        if "時限選択" not in ch:
            raise RuntimeError("选课后未进入「時限選択」页(对象列表结构可能变了)")
        return cu, ch

    def _select_listview(self, url, html_text, list_id, index):
        """通用 ob-listview 选中第 index 项并回发(选课、选时限都用它)。

        机制(逆向自框架 JS):
          1) 父列表的 _pbcd 写 {"selected":{"targetIndexes":[index],"lstvid":<list_id>}}
          2) _slinds 写 [index]
          3) 点提交按钮 lst_pbt 触发回发
        注意:時限明细是内层列表 lstDetail_N,其回发数据仍注册在父列表 lst 上,
             只是 lstvid 用内层 id。所以 trigger 字段始终是 ctl00$Contents$lst_*。
        """
        pbcd = json.dumps(
            {"selected": {"targetIndexes": [index], "lstvid": list_id}},
            separators=(",", ":"))
        d = self.vs(html_text)
        d.update({
            "__EVENTTARGET": "", "__EVENTARGUMENT": "", "__LASTFOCUS": "",
            "ctl00$ctl03": "", "_x0_value": self.hid(html_text, "_x0_value"),
            "messageArea_messages": "",
            "ctl00$Contents$lst_cmd": "[]",
            "ctl00$Contents$lst_pbcd": pbcd,
            "ctl00$Contents$lst_slinds": "[%d]" % index if list_id == "lst" else "[]",
            "ctl00$Contents$lst_pbt": "",
        })
        return self.post(url, d, ref=url)

    def next_week(self, url, html_text):
        d = self.vs(html_text)
        d.update({
            "__EVENTTARGET": "", "__EVENTARGUMENT": "", "__LASTFOCUS": "",
            "ctl00$ctl03": "", "_x0_value": self.hid(html_text, "_x0_value"),
            "messageArea_messages": "",
            "ctl00$Contents$btnNextWeek": "",
        })
        return self.post(url, d, ref=url)


# ───────────────────── 解析「時限選択」页 ─────────────────────
def parse_days(html_text):
    """返回 [(dayIdx, 'YYYY/MM/DD', weekday, badge), ...](本周 7 天)。"""
    out = []
    for m in re.finditer(
        r'class="lsvih"\s+idx="(\d+)".*?(\d{4}/\d{2}/\d{2})\s*\(([月火水木金土日])\)'
        r'.*?<span class="badge[^"]*">([^<]*)</span>', html_text, re.S):
        out.append((int(m.group(1)), m.group(2), m.group(3), _h.unescape(m.group(4))))
    return out


def parse_day_periods(html_text, day_idx):
    """解析某天 detail 列表里的可选时限项,返回 [(periodIdx, label), ...]。
    × 满员的天 detail 为空。空位天里每个可选时限是一行 lbl(排除日期行与 '-')。"""
    seg = re.search(
        r'id="lstDetail_%d".*?(?=id="lstDetail_%d"|id="selectWeekArea"|id="pnlRoot_e")'
        % (day_idx, day_idx + 1), html_text, re.S)
    if not seg:
        return []
    block = seg.group(0)
    labels = re.findall(r'<input[^>]*class="lsvih"[^>]*idx="(\d+)"[^>]*>.*?'
                        r'<span class="lbl">([^<]+)</span>', block, re.S)
    periods = []
    for idx, lbl in labels:
        lbl = lbl.strip()
        if re.match(r'^\d{4}/\d{2}/\d{2}', lbl):   # 跳过日期标题行
            continue
        if lbl in ("-", "×", ""):
            continue
        periods.append((int(idx), lbl))
    return periods


def scan_window(sess):
    """登录并扫描整个可预约窗口。返回:
       (timeslot_url, timeslot_html_of_week_with_slot, [(date, weekday, [(pidx,label)..]) ...])
       列表按日期升序,只含有空位的天。找不到则第三项为空列表。"""
    url, html_text = sess.login_to_timeslot()
    found = []
    saved_url, saved_html = url, html_text
    for w in range(WEEKS_TO_SCAN):
        days = parse_days(html_text)
        if not days:
            break
        rng = f"{days[0][1]}~{days[-1][1]}"
        open_days = [d for d in days if d[3] != FULL_MARK]
        log(f"  周{w} {rng}  非×天: " +
            (", ".join(f"{d[1]}({d[3]})" for d in open_days) if open_days else "无"))
        for (didx, date, wd, badge) in open_days:
            periods = parse_day_periods(html_text, didx)
            found.append((date, wd, periods, w, didx))
            if not saved_html or saved_url == url:
                saved_url, saved_html = url, html_text
        # 翻到下一周
        if w < WEEKS_TO_SCAN - 1:
            nu, nh = sess.next_week(url, html_text)
            if "時限選択" not in nh:
                break
            # 服务端到窗口边界会钳住(日期不变),检测到重复就停
            if parse_days(nh) and parse_days(nh)[0][1] == days[0][1]:
                break
            url, html_text = nu, nh
    found.sort(key=lambda x: x[0])
    return saved_url, saved_html, found


# ───────────────────── 半自动:走到确认页 ─────────────────────
def proceed_to_confirm(sess, url, html_text, date, day_idx, period_idx):
    """选中某天某时限,走到确认页前停下。返回 (confirm_url, confirm_html)。
    ⚠️ 未实地验证(编写时无可约时段)。异常时 dump 到 /tmp 并抛错。"""
    cu, ch = sess._select_listview(url, html_text, "lstDetail_%d" % day_idx, period_idx)
    dump = "/tmp/mfds_confirm_dump.html"
    open(dump, "w").write(ch)
    return cu, ch


def find_confirm_button(html_text):
    """在确认页里找「予約する/確定/登録」之类的提交按钮,返回 (name, value) 或 None。"""
    for m in re.finditer(r'<(?:input|button)\b[^>]*name="([^"]*)"[^>]*value="([^"]*)"',
                         html_text):
        name, val = m.group(1), m.group(2)
        if any(k in name for k in ("Kakutei", "Yoyaku", "Touroku", "Toroku", "Kettei")) \
           or any(k in val for k in ("予約", "確定", "登録", "決定")):
            # 排除菜单/登出/翻周
            if any(b in name for b in ("Menu", "LogOut", "Week", "Top", "Reload")):
                continue
            return name, _h.unescape(val)
    return None


def submit_confirm(sess, url, html_text, btn_name, btn_val):
    d = sess.vs(html_text)
    d.update({
        "__EVENTTARGET": "", "__EVENTARGUMENT": "", "__LASTFOCUS": "",
        "ctl00$ctl03": "", "_x0_value": sess.hid(html_text, "_x0_value"),
        "messageArea_messages": "",
        btn_name: btn_val,
    })
    return sess.post(url, d, ref=url)


# ───────────────────────── 主流程 ─────────────────────────
def log_found(found):
    """打印空位明细,返回 summary 行列表。"""
    summary_lines = []
    for (date, wd, periods, w, didx) in found:
        plist = ", ".join(p[1] for p in periods) if periods else "(明细为空/待展开)"
        log(f"   {date}({wd})  时限: {plist}")
        summary_lines.append(f"{date}({wd}) {plist}")
    return summary_lines


def slot_keys(found):
    """把当前空位拍平成可比较的键集合,用于去重(同一空位不重复推送)。"""
    keys = set()
    for (date, wd, periods, w, didx) in found:
        if periods:
            for (pidx, plabel) in periods:
                keys.add((date, plabel))
        else:
            keys.add((date, "(明细待展开)"))
    return keys


def notify_loop(interval):
    """纯提醒模式:持续轮询,只在出现【新】空位时推 Bark,从不下单。
    去重逻辑:每轮把 notified 同步成当前空位集——
      · 新冒出来的 → 推送
      · 一直在的   → 不重复推
      · 消失后再开 → 视为新的,再次推送"""
    log(f"【纯提醒模式】每 ~{interval}s 轮询一次,发现新空位推 Bark,不下单。Ctrl-C 退出。")
    notified = set()
    while True:
        try:
            sess = Session()
            _, _, found = scan_window(sess)
            cur = slot_keys(found) if found else set()
            new = cur - notified
            if new:
                log("★★★ 发现新空位 ★★★")
                summary = log_found(found)
                bark_push("🏍 教習空位放出!",
                          "MT普自二 可约(请尽快手动预约):\n" + "\n".join(summary),
                          level="timeSensitive")
            elif cur:
                log("有空位但已推送过,跳过。")
            else:
                log("窗口内全部 ×,无空位。")
            notified = cur
        except KeyboardInterrupt:
            log("已手动退出。")
            break
        except Exception as e:
            log(f"本轮出错(忽略,继续轮询):{e}")
        sleep = interval + random.randint(0, 20)
        log(f"  下一轮 {sleep}s 后 …")
        try:
            time.sleep(sleep)
        except KeyboardInterrupt:
            log("已手动退出。")
            break


def one_pass(do_book):
    """跑一轮:扫描 → 若有空位则(半自动)走到确认页。返回 True 表示已抢到/已提交。"""
    sess = Session()
    ts_url, ts_html, found = scan_window(sess)

    if not found:
        log("本轮:窗口内全部 ×,无空位。")
        return False

    # 命中!按最早日期 + 最早时限
    log("★★★ 发现空位 ★★★")
    summary_lines = log_found(found)

    # Bark:一发现就推,确保即便后续半自动等你确认也不会错过
    bark_push("🏍 教習空位放出!",
              "MT普自二 可约:\n" + "\n".join(summary_lines),
              level="timeSensitive")

    target = found[0]
    date, wd, periods, w, didx = target
    if not periods:
        log("最早空位天的时限明细解析为空——请立刻打开浏览器手动预约,或检查 detail 解析规则。")
        return False

    pidx, plabel = periods[0]
    log(f"→ 目标:{date}({wd}) 的「{plabel}」")

    if not do_book:
        log("(--once 仅查询模式,不下单)")
        return True

    # 走到确认页
    log("正在进入确认页 ...")
    try:
        cu, ch = proceed_to_confirm(sess, ts_url, ts_html, date, didx, pidx)
    except Exception as e:
        log(f"进入确认页失败:{e};页面已 dump 到 /tmp/mfds_confirm_dump.html,请改用浏览器。")
        return False

    btn = find_confirm_button(ch)
    title = re.search(r'<title>([^<]*)</title>', ch)
    log(f"确认页 title: {title.group(1).strip() if title else '?'}")

    if not btn:
        log("未在确认页找到「予約する/確定」按钮——可能流程多一步或字段名不同。")
        log("页面已 dump 到 /tmp/mfds_confirm_dump.html,请打开浏览器手动完成最后一步。")
        return False

    log(f"找到确认按钮: {btn[0]} = 「{btn[1]}」")

    # 半自动:等用户确认
    if not AUTO_CONFIRM:
        print("\n" + "=" * 56)
        print(f"  即将预约: {date}({wd})  {plabel}")
        print(f"  确认动作: 点击「{btn[1]}」")
        print("=" * 56)
        ans = input("  确认提交预约? 输入 y 提交,其它任意键放弃: ").strip().lower()
        if ans != "y":
            log("已放弃,未提交。会话结束(时段未被占用)。")
            return False

    fu, fh = submit_confirm(sess, cu, ch, btn[0], btn[1])
    open("/tmp/mfds_result_dump.html", "w").write(fh)
    ok = any(k in fh for k in ("完了", "予約しました", "受付ました", "登録しました"))
    if ok:
        log(f"✅ 预约成功:{date}({wd}) {plabel}")
        bark_push("✅ 预约成功", f"{date}({wd}) {plabel} 已预约", level="timeSensitive")
    else:
        log("提交完成,但未检测到明确成功文案——请到「予約一覧」或浏览器核对。"
            "结果已 dump 到 /tmp/mfds_result_dump.html")
        bark_push("⚠️ 预约结果待确认",
                  f"{date}({wd}) {plabel} 已提交但未见成功文案,请手动核对", level="timeSensitive")
    return True


def main():
    ap = argparse.ArgumentParser(description="OBIC7 みかど 半自动抢最早空位")
    ap.add_argument("--once", action="store_true", help="只查一次当前空位,不轮询、不下单")
    ap.add_argument("--notify-only", action="store_true",
                    help="纯提醒模式:持续轮询,发现新空位推 Bark,不下单(服务器无人值守用)")
    ap.add_argument("--interval", type=int, default=DEFAULT_INTERVAL,
                    help="轮询间隔秒数(默认 %d)" % DEFAULT_INTERVAL)
    args = ap.parse_args()

    missing = [k for k, v in (("MFDS_P_TOKEN", P_TOKEN),
                              ("MFDS_ACCOUNT", ACCOUNT),
                              ("MFDS_PASSWORD", PASSWORD)) if not v]
    if missing:
        log("缺少必要配置:" + ", ".join(missing))
        log("请复制 .env.example 为 .env 并填好(或导出对应环境变量)。")
        sys.exit(1)

    log(f"启动:账号 {ACCOUNT},目标 教習対象 index={LESSON_INDEX}(MT普自二),"
        f"扫描 {WEEKS_TO_SCAN} 周")

    if args.once:
        try:
            one_pass(do_book=False)
        except Exception as e:
            log(f"出错:{e}")
        return

    if args.notify_only:
        notify_loop(args.interval)
        return

    log(f"进入半自动轮询模式,间隔约 {args.interval}s(+抖动)。Ctrl-C 退出。")
    while True:
        try:
            got = one_pass(do_book=True)
            if got:
                log("流程结束,退出轮询。")
                break
        except KeyboardInterrupt:
            log("已手动退出。")
            break
        except Exception as e:
            log(f"本轮出错(忽略,继续轮询):{e}")
        sleep = args.interval + random.randint(0, 20)
        log(f"  下一轮 {sleep}s 后 …")
        try:
            time.sleep(sleep)
        except KeyboardInterrupt:
            log("已手动退出。")
            break


if __name__ == "__main__":
    main()
