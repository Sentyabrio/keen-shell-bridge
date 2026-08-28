# Keen Shell Bridge

HTTP-мост к Linux shell на **Keenetic / Entware**: один раз поднял службу — дальше команды с ПК (или агента) без танцев с SSH и `exec sh`.

- Слушает **только LAN-IP** роутера (`HOST=lan`)
- Клиенты **не из частных сетей** отбрасываются
- Порт меняется: `restart --port 9090`
- Без пароля внутри LAN — не пробрасывай порт в интернет

## Быстрая установка (opkg feed)

На роутере (`exec sh`). Сначала HTTPS-wget (штатный BusyBox `wget` GitHub не качает):

```sh
opkg update
opkg install wget-ssl ca-certificates
```

Потом feed:

```sh
mkdir -p /opt/etc/opkg
cat >/opt/etc/opkg/keen-shell-bridge.conf <<'EOF'
src/gz keen-shell-bridge https://github.com/Sentyabrio/keen-shell-bridge/releases/latest/download
EOF

opkg update
opkg install keen-shell-bridge
```

Если `opkg update` всё ещё ругается на https — проверь, что вызывается `/opt/bin/wget` (из `wget-ssl`), а не BusyBox.
Проверка:

```sh
/opt/etc/init.d/S99keen-shell-bridge status
wget -qO- http://192.168.1.1:8787/health
```

## Установка одним файлом (.ipk)

```sh
cd /tmp
wget -O keen-shell-bridge.ipk \
  https://github.com/Sentyabrio/keen-shell-bridge/releases/latest/download/keen-shell-bridge_1.0.0_all.ipk
opkg install keen-shell-bridge.ipk
```

(Версию в имени файла смотри на странице Releases.)

## Управление

```sh
/opt/etc/init.d/S99keen-shell-bridge start|stop|restart|status|show
/opt/etc/init.d/S99keen-shell-bridge restart --port 9090
/opt/etc/init.d/S99keen-shell-bridge restart --host lan
```

Конфиг: `/opt/etc/keen-shell-bridge.conf`

## Keenetic: `/bin/sh` и режим `--session`

На Keenetic **`/bin/sh` — это ndmc CLI**, а не обычный POSIX-shell. Для **oneshot** (`exec --wait "команда"`) этого хватает: bridge запускает `/bin/sh -c '…'`, и Entware-команды работают.

**Session-режим** (`exec --session`) держит долгоживущий shell с pipe на stdin. ndmc в таком режиме сразу падает (`Cli::Main: failed to initialize`), job уходит в `session shell closed while job running`.

Нужен Entware shell:

```sh
# разово при перезапуске
KEEN_BRIDGE_SHELL=/opt/bin/sh /opt/etc/init.d/S99keen-shell-bridge restart

# или постоянно — добавить в /opt/etc/keen-shell-bridge.conf и restart:
export KEEN_BRIDGE_SHELL=/opt/bin/sh
```

Проверка session после перезапуска:

```sh
wget -qO- http://192.168.1.1:8787/health
# с ПК:
python pc/keenctl.py exec --session --wait "cd /opt && pwd"   # → /opt
python pc/keenctl.py exec --session --wait "pwd"              # → /opt (cwd сохранился)
python pc/keenctl.py session-reset
```

## Клиент с ПК

```powershell
$env:KEEN_BRIDGE_URL = "http://192.168.1.1:8787"
python pc\keenctl.py health
python pc\keenctl.py exec --wait "uname -a"
python pc\keenctl.py exec -f "logread -f"
python pc\keenctl.py status last
python pc\keenctl.py kill last
```

Сессия (`cd`/`export` сохраняются):

```powershell
python pc\keenctl.py exec --session --wait "cd /opt && pwd"
python pc\keenctl.py session-reset
```

## Состав репозитория

| Путь | Назначение |
|------|------------|
| `router/` | служба на роутере |
| `pc/keenctl.py` | CLI с ПК |
| `packaging/` | сборка `.ipk` + Packages |
| `.github/workflows/release.yml` | релиз по тегу `v*` |

## Сборка пакета локально

```bash
./packaging/build-ipk.sh
ls dist/
```

Релиз: пуш тега `v1.0.1` → CI кладёт `.ipk`, `Packages`, `Packages.gz` в GitHub Release.

## Лицензия

MIT — см. [LICENSE](LICENSE).
