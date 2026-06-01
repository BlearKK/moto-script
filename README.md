# moto-script

みかど自動車学校(OBIC7 ﾓﾊﾞｲﾙ予約)的「MT普自二(普通自動二輪)」技能教习空位监控脚本。
纯 Python3 标准库,无第三方依赖。

> ⚠️ 这是个人效率脚本,只操作你**本人**的账号。预约系统的服务条款可能限制自动化/高频访问,
> 请自行确认。脚本默认温和轮询(90s + 抖动),请勿调到秒级猛刷。

## 功能

- 登录 → 选「MT普自二」→ 扫描可预约窗口(约 2 周)→ 识别最早空位
- **纯提醒模式**(推荐,无人值守):发现新空位立刻推送 [Bark](https://bark.day.app/),不下单,带去重防刷屏
- **半自动模式**:走到「确认预约」前停下,终端按 `y` 才提交(下单步骤逆向实现,未实地验证)

## 配置

所有敏感信息走环境变量 / `.env`,**不硬编码**:

```bash
cp .env.example .env    # 然后编辑 .env 填入账号/密码/入口令牌/Bark key
```

`.env` 已被 `.gitignore` 忽略,不会上传。

## 运行

```bash
python3 mfds_yoyaku.py --once          # 查一次当前空位(测试)
python3 mfds_yoyaku.py --notify-only   # 纯提醒:持续轮询,发现新空位推 Bark,不下单
python3 mfds_yoyaku.py                  # 半自动:走到确认页等你按 y
python3 mfds_yoyaku.py --interval 120   # 自定义轮询间隔(秒)
```

## 服务器常驻部署

见 [DEPLOY_droplet.md](DEPLOY_droplet.md)(systemd,开机自启 + 崩溃自动重启)。
