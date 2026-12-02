"""Сканирование сети: у каких адресов открыт порт SSH, и что там (Linux / MikroTik / другое)."""
from __future__ import annotations

import ipaddress
import socket
import threading
from concurrent.futures import ThreadPoolExecutor

MAX_HOSTS = 65536


def parse_targets(text: str) -> list[str]:
    """«192.168.1.0/24», «10.0.0.1-50», «10.0.0.1-10.0.0.80», «1.2.3.4», несколько через запятую/пробел."""
    out: list[str] = []
    for part in text.replace(";", ",").replace(" ", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "/" in part:
            net = ipaddress.ip_network(part, strict=False)
            hosts = list(net.hosts()) if net.num_addresses > 2 else list(net)
            out += [str(h) for h in hosts]
        elif "-" in part:
            a, b = part.split("-", 1)
            start = ipaddress.ip_address(a.strip())
            b = b.strip()
            end = ipaddress.ip_address(b) if "." in b else ipaddress.ip_address(str(start).rsplit(".", 1)[0] + "." + b)
            if int(end) < int(start):
                raise ValueError(f"Диапазон наоборот: {part}")
            out += [str(ipaddress.ip_address(i)) for i in range(int(start), int(end) + 1)]
        else:
            out.append(str(ipaddress.ip_address(part)))
        if len(out) > MAX_HOSTS:
            raise ValueError(f"Слишком много адресов (больше {MAX_HOSTS}) — сузьте сеть")
    seen, res = set(), []
    for ip in out:
        if ip not in seen:
            seen.add(ip)
            res.append(ip)
    return res


def parse_ports(text: str) -> list[int]:
    ports = []
    for p in text.replace(" ", ",").split(","):
        if p.strip():
            v = int(p)
            if not 1 <= v <= 65535:
                raise ValueError(f"Неверный порт: {p}")
            ports.append(v)
    return ports or [22]


def local_networks() -> list[str]:
    """Сети этого компьютера (/24 вокруг своих адресов) — для подсказки."""
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    nets = []
    for ip in sorted(ips):
        if ip.startswith("127.") or ip.startswith("169.254."):
            continue
        n = str(ipaddress.ip_network(ip + "/24", strict=False))
        if n not in nets:
            nets.append(n)
    return nets


def kind_from_banner(banner: str) -> str:
    b = banner.lower()
    if "rosssh" in b:
        return "MikroTik"
    for name in ("ubuntu", "debian", "raspbian", "centos", "red hat", "freebsd"):
        if name in b:
            return "Linux (" + name.title() + ")"
    if "openssh" in b and "windows" in b:
        return "Windows"
    if "openssh" in b or "dropbear" in b:
        return "Linux / Unix"
    return "SSH"


def probe(ip: str, port: int, timeout: float) -> dict | None:
    try:
        with socket.create_connection((ip, port), timeout=timeout) as s:
            s.settimeout(max(timeout, 1.5))
            try:
                banner = s.recv(256).decode("latin-1", "replace").strip().splitlines()[0]
            except (OSError, IndexError):
                banner = ""
    except OSError:
        return None
    return {"ip": ip, "port": port, "banner": banner, "kind": kind_from_banner(banner), "name": ""}


def resolve_name(ip: str) -> str:
    try:
        return socket.gethostbyaddr(ip)[0]
    except (OSError, UnicodeError):
        return ""


class Scan:
    """Фоновое сканирование: on_found(dict), on_progress(done, total), on_done()."""

    def __init__(self, ips: list[str], ports: list[int], timeout: float = 0.6, workers: int = 128):
        self.jobs = [(ip, p) for ip in ips for p in ports]
        self.timeout, self.workers = timeout, workers
        self.stop = threading.Event()
        self.done = 0
        self._lk = threading.Lock()

    def run(self, on_found, on_progress, on_done):
        def one(job):
            if self.stop.is_set():
                return
            r = probe(job[0], job[1], self.timeout)
            if r and not self.stop.is_set():
                r["name"] = resolve_name(r["ip"])
                on_found(r)
            with self._lk:
                self.done += 1
                d = self.done
            on_progress(d, len(self.jobs))

        def work():
            with ThreadPoolExecutor(self.workers) as ex:
                list(ex.map(one, self.jobs))
            on_done()
        threading.Thread(target=work, daemon=True).start()
