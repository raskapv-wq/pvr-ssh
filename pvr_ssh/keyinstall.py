"""Установка открытого ключа на сервер через уже открытое SSH-подключение и отключение входа по паролю.
Linux и MikroTik (RouterOS). Без GUI — только команды и разбор ответа."""
from __future__ import annotations

import io
import shlex

import paramiko

TAG = "rutoken-pvr-ssh"
DROPIN = "/etc/ssh/sshd_config.d/00-pvr-keys-only.conf"


class InstallError(Exception):
    pass


def is_routeros(cli: paramiko.SSHClient) -> bool:
    tr = cli.get_transport()
    return bool(tr and "ROSSSH" in (tr.remote_version or ""))


def run(cli: paramiko.SSHClient, cmd: str, stdin_data: str | None = None, timeout: float = 25) -> tuple[int, str]:
    chan = cli.get_transport().open_session(timeout=timeout)
    chan.settimeout(timeout)
    chan.exec_command(cmd)
    if stdin_data is not None:
        chan.sendall(stdin_data.encode())
        chan.shutdown_write()
    out = b""
    try:
        while True:
            d = chan.recv(65536)
            if not d:
                break
            out += d
        while chan.recv_stderr_ready():
            out += chan.recv_stderr(65536)
    except Exception as e:  # noqa: BLE001
        raise InstallError(f"Нет ответа от сервера: {e}") from e
    rc = chan.recv_exit_status()
    chan.close()
    return rc, out.decode("utf-8", "replace").strip()


# ---------------- Linux
def linux_add(cli, pub_line: str) -> str:
    """-> 'added' | 'already'. Ключ кладётся текущему пользователю."""
    body = pub_line.split()[1]
    q = shlex.quote(pub_line)
    script = (
        "umask 077; mkdir -p ~/.ssh; F=~/.ssh/authorized_keys; touch $F; "
        f"if grep -qF {shlex.quote(body)} $F; then echo PVR_ALREADY; else "
        "cp $F $F.bak-pvr 2>/dev/null; "
        "[ -s $F ] && [ -n \"$(tail -c1 $F)\" ] && echo >> $F; "
        f"printf '%s\\n' {q} >> $F && echo PVR_ADDED; fi; chmod 700 ~/.ssh; chmod 600 $F 2>/dev/null; true")
    rc, out = run(cli, f"sh -c {shlex.quote(script)}")
    if "PVR_ALREADY" in out:
        return "already"
    if "PVR_ADDED" in out:
        return "added"
    raise InstallError(f"Не удалось записать ключ: {out or rc}")


def linux_user(cli) -> str:
    return run(cli, "id -un")[1].strip()


def linux_disable_password(cli, sudo_password: str | None = None) -> str:
    """Отключить вход по паролю (sshd). Способ 1: файл в sshd_config.d (+ строка Include, если её нет).
    Если sshd его не принял (старый OpenSSH без Include) — способ 2: строки в начало sshd_config.
    Каждый шаг проверяется sshd -t; при ошибке всё возвращается как было."""
    lines = "PasswordAuthentication no\\nChallengeResponseAuthentication no\\nPermitRootLogin prohibit-password\\n"
    script = (
        "C=/etc/ssh/sshd_config; cp $C $C.bak-pvr; SSHD=$(command -v sshd || echo /usr/sbin/sshd); "
        "restore() { cp $C.bak-pvr $C; rm -f " + DROPIN + "; }; "
        "mkdir -p /etc/ssh/sshd_config.d; "
        "grep -qiE '^[[:space:]]*Include[[:space:]]+/etc/ssh/sshd_config.d' $C || sed -i '1i Include /etc/ssh/sshd_config.d/*.conf' $C; "
        "printf '# PVR SSH: only keys\\n" + lines + "' > " + DROPIN + "; chmod 644 " + DROPIN + "; "
        "if ! $SSHD -t 2>/dev/null; then restore; "
        "  { printf '# PVR SSH: only keys\\n" + lines + "'; cat $C.bak-pvr; } > $C; "
        "  if ! $SSHD -t 2>/tmp/pvr_sshd_err; then restore; echo PVR_BADCONF; cat /tmp/pvr_sshd_err; exit 0; fi; fi; "
        "(systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || service ssh reload 2>/dev/null "
        "|| service sshd reload 2>/dev/null || kill -HUP $(cat /var/run/sshd.pid 2>/dev/null)) >/dev/null 2>&1; "
        "echo PVR_PA=$($SSHD -T 2>/dev/null | awk '/^passwordauthentication/{print $2}')")
    if linux_user(cli) == "root":
        rc, out = run(cli, f"sh -c {shlex.quote(script)}")
    else:
        if not sudo_password:
            raise InstallError("NEED_SUDO")
        rc, out = run(cli, f"sudo -S -p '' sh -c {shlex.quote(script)}", stdin_data=sudo_password + "\n")
        low = out.lower()
        if "incorrect password" in low or "попробуйте" in low or "not in the sudoers" in low or "неверный пароль" in low:
            raise InstallError("sudo не принял пароль или у пользователя нет прав sudo")
    if "PVR_BADCONF" in out:
        raise InstallError("sshd не принял настройку — всё возвращено как было:\n" + out.split("PVR_BADCONF", 1)[1].strip())
    if "PVR_PA=no" in out:
        return "Вход по паролю на сервере отключён (PasswordAuthentication no)."
    raise InstallError(f"Не удалось подтвердить отключение пароля: {out[-400:] or rc}")


# ---------------- MikroTik
def ros_has_key(cli, user: str) -> bool:
    _, out = run(cli, "/user ssh-keys print detail without-paging")
    blocks = out.split("\n\n") if "\n\n" in out else out.splitlines()
    return any(TAG in b and user in b for b in blocks) or (TAG in out and user in out)


def ros_add(cli, user: str, pub_line: str) -> str:
    if ros_has_key(cli, user):
        return "already"
    _, out = run(cli, f'/user ssh-keys add user="{user}" key="{pub_line}"')
    if out and any(w in out.lower() for w in ("expected", "syntax error", "bad command", "unknown parameter",
                                              "no such", "failure")):
        # старый RouterOS: только импорт из файла
        try:
            sftp = cli.open_sftp()
            sftp.putfo(io.BytesIO((pub_line + "\n").encode()), "pvr_rutoken.pub")
            sftp.close()
        except Exception as e:  # noqa: BLE001
            raise InstallError(f"RouterOS не принял ключ ({out}); загрузить файлом тоже не вышло: {e}") from e
        _, out = run(cli, f'/user ssh-keys import public-key-file=pvr_rutoken.pub user="{user}"')
    if not ros_has_key(cli, user):
        raise InstallError(f"Ключ не появился в /user ssh-keys: {out}")
    return "added"


def ros_disable_password(cli) -> str:
    _, out = run(cli, "/ip ssh set password-authentication=no")
    if out and any(w in out.lower() for w in ("expected", "unknown", "syntax", "failure", "bad")):
        # RouterOS до 7.2x: пароль у пользователя с ключом и так не принимается (always-allow-password-login=no)
        _, o2 = run(cli, "/ip ssh set always-allow-password-login=no")
        return ("На этой версии RouterOS вход по паролю для пользователя с ключом отключается сам "
                "(always-allow-password-login=no).") + (f" [{o2}]" if o2 else "")
    return "Вход по SSH с паролем на роутере отключён (/ip ssh password-authentication=no). Winbox с паролем работает."
