#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $EUID == 0 ]] || { echo '请用 sudo bash deploy/install.sh 执行'; exit 1; }
id hermes >/dev/null
test -r /home/hermes/.hermes/config.yaml
test -r /home/hermes/.hermes/.env
/usr/bin/python3 -B test_mai.py
install -d /opt/maimai /etc/systemd/system/hermes-telegram.service.d
install -m 644 maimai.py auth.py visitor_web.py index.html /opt/maimai/
install -m 644 deploy/maimai.service /etc/systemd/system/
install -m 644 deploy/gateway.conf /etc/systemd/system/hermes-telegram.service.d/maimai.conf
if [[ ! -e /etc/maimai.conf ]]; then install -m 600 deploy/maimai.conf.example /etc/maimai.conf; fi
systemctl daemon-reload
systemctl enable maimai
systemctl restart maimai
for i in {1..30}; do
  if curl -fsS -o /dev/null --unix-socket /run/maimai/admin.sock http://127.0.0.1:9135/ 2>/dev/null; then break; fi
  sleep 1
done
curl -fsS -o /dev/null --unix-socket /run/maimai/admin.sock http://127.0.0.1:9135/
systemctl restart hermes-telegram
echo '请进行宝塔反代，目标 http://127.0.0.1:9137 ，保留原始 Host 和路径，并启用 HTTPS。'
printf '专属后台路径 %s\n' "$(cat /var/lib/maimai/admin-path)"
if [[ -f /var/lib/maimai/setup-code ]]; then
  if [[ -t 1 ]]; then
    printf '首次设置时在 HTTPS 域名后粘贴以下内容，请勿分享\n%s#%s\n' "$(cat /var/lib/maimai/admin-path)" "$(cat /var/lib/maimai/setup-code)"
  else
    echo '首次设置凭据保存在 /var/lib/maimai/setup-code，请在受信终端读取。'
  fi
fi
