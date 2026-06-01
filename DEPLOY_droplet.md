# 在服务器上常驻部署(纯提醒模式 + systemd)

脚本零依赖(只用 Python3 标准库),不需要 Docker / venv。
把 `<DROPLET>` 换成你的服务器地址(如 `root@159.x.x.x` 或 SSH 别名)。

## 1) 把代码拉到服务器

```bash
ssh <DROPLET>
cd /opt
git clone https://github.com/BlearKK/moto-script.git mfds
cd /opt/mfds
```

## 2) 配置 .env(密钥不在仓库里,需手动建)

```bash
cp .env.example .env
chmod 600 .env
vi .env          # 填入 MFDS_ACCOUNT / MFDS_PASSWORD / MFDS_P_TOKEN / BARK_BASE
```

## 3) 先手动验证

```bash
python3 mfds_yoyaku.py --once    # 无空位会打印"全部 ×";报缺配置说明 .env 没填对
```

## 4) 装 systemd 服务(开机自启 + 崩溃自动重启)

```bash
cp /opt/mfds/mfds-yoyaku.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now mfds-yoyaku.service
```

> service 里 `WorkingDirectory=/opt/mfds`、`ExecStart=/usr/bin/python3 ... --notify-only`。
> 若 `which python3` 不是 `/usr/bin/python3`,改 service 的 ExecStart;
> 若代码不在 /opt/mfds,改 WorkingDirectory 和路径。

## 5) 运维

```bash
systemctl status mfds-yoyaku            # 状态
journalctl -u mfds-yoyaku -f            # 实时日志
systemctl restart mfds-yoyaku           # 改 .env / 拉新代码后重启
git -C /opt/mfds pull && systemctl restart mfds-yoyaku   # 更新代码
systemctl disable --now mfds-yoyaku     # 停 + 取消自启
```

## 注意

- **纯提醒**:服务器只推送、不下单。收到 Bark 后请尽快**自己在浏览器/手机**完成预约。
- 密钥只在 `.env`(已 `chmod 600`、已 gitignore),不要写进源码、不要提交。
- 别把 `--interval` 调到秒级:温和轮询既礼貌也防风控,90s 对"提前 2 周放号"足够。
