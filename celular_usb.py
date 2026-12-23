#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
celular_usb.py — assistente para celular Android conectado por USB (via ADB)
===========================================================================

O que ele faz:
  * Detecta o celular conectado no USB (e espera você conectar, se precisar)
  * Puxa as informações do aparelho: modelo, Android, resolução, DPI (densidade),
    tamanho da tela em polegadas e dp, bateria, armazenamento e memória
  * Abre aplicativos: WhatsApp, WhatsApp Business, Instagram, etc.
  * Abre direto uma conversa no WhatsApp (com mensagem pré-preenchida)
  * Lista os apps instalados
  * Tira screenshot da tela e salva no PC
  * Controla o celular: tocar, deslizar, digitar texto, teclas (home, back, ...)
  * Puxa arquivos do celular para o PC (fotos, downloads, WhatsApp, tudo...)
  * Envia arquivos do PC para o celular
  * Grava vídeo da tela (screenrecord)
  * Instala e desinstala apps (APK)
  * "Avisar celular": manda uma notificação surpresa na tela do aparelho
  * Executa comandos ADB/shell personalizados
  * Extras: abre links e telas de configurações, mexe no volume/mídia,
    gerencia apps (parar, limpar dados, congelar/reativar), mostra a bateria
    em detalhes, lê o logcat, reinicia/desliga e salva relatório .txt

Requisitos no Windows:
  1. Python 3.8 ou mais novo (https://www.python.org/downloads/ — marque "Add to PATH")
  2. No celular: Opções do desenvolvedor > Depuração USB ativada
  3. O ADB (platform-tools): se não estiver no PC, o próprio script oferece baixar
     o pacote oficial do Google automaticamente (ou coloque a pasta platform-tools
     ao lado deste arquivo).

Uso:
  python celular_usb.py                 -> menu interativo em tela cheia (detecta o celular)
                                            fundo preto, caveira 3D em pontos; setas ↑↓ navegam
                                            (↓ gira a caveira 360°), ←→ trocam entre as 4 abas.
                                            A caveira dá risada com áudio a cada 12s (várias
                                            animações de risada e de ociosidade entre elas) e
                                            cada opção do menu abre uma janela estilo cmd preta
                                            e vermelha com efeito 3D. (CELULAR_USB_MUDO=1 desliga o som)
  python celular_usb.py auto            -> espera o celular e faz tudo sozinho (salva na pasta do script)
  python celular_usb.py info            -> só mostra as informações
  python celular_usb.py abrir whatsapp  -> abre um app
  python celular_usb.py whatsapp 5511999999999 "Oi!"
  python celular_usb.py avisar           -> notificação "VOÇE FOI HAKEADO Kkkk"
  python celular_usb.py screenshot
  python celular_usb.py gravar 10        -> grava 10s da tela
  python celular_usb.py puxar dcim
  python celular_usb.py enviar foto.jpg  -> envia arquivo para /sdcard/Download
  python celular_usb.py --help          -> lista todos os comandos
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import os
import random
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import traceback
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuração básica / console
# ---------------------------------------------------------------------------

IS_WINDOWS = os.name == "nt"
BASE_DIR = Path(__file__).resolve().parent
CRIAR_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0
CORES = False


def preparar_console() -> None:
    # Deixa o console em UTF-8 (acentos) e ativa cores ANSI no Windows.
    global CORES
    for fluxo in (sys.stdout, sys.stderr):
        try:
            fluxo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if IS_WINDOWS:
        os.system("")  # truque que ativa sequências ANSI no cmd/PowerShell antigos
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW("Celular USB · assistente ADB")
        except Exception:
            pass
    CORES = bool(getattr(sys.stdout, "isatty", lambda: False)()) and not os.environ.get("NO_COLOR")


def cor(texto: str, codigo: str) -> str:
    return f"\033[{codigo}m{texto}\033[0m" if CORES else texto


def ok(texto: str) -> str:
    return cor("✔ " + texto, "32")


def erro(texto: str) -> str:
    return cor("✘ " + texto, "31")


def aviso(texto: str) -> str:
    return cor("! " + texto, "33")


def titulo(texto: str) -> None:
    print()
    print(cor(f"── {texto} " + "─" * max(0, 62 - len(texto)), "1;36"))


def secao(texto: str) -> None:
    resto = max(0, 64 - len(texto) - 5)
    print(cor(f"  ── {texto} " + "─" * resto, "90"))


def opcao(numero, texto: str, dica: str = "") -> None:
    extra = cor(f"  {dica}", "90") if dica else ""
    print(f"  {cor(f'{numero:>3}', '1;36')}  {texto}{extra}")


def barra(fracao: float, largura: int = 16) -> str:
    # Barra de progresso colorida (verde/amarelo/vermelho conforme o valor).
    if fracao is None or fracao < 0:
        return cor("░" * largura, "90")
    fracao = max(0.0, min(1.0, fracao))
    codigo = "32" if fracao >= 0.5 else ("33" if fracao >= 0.2 else "31")
    cheio = round(fracao * largura)
    return cor("█" * cheio, codigo) + cor("░" * (largura - cheio), "90")


def mostrar_banner() -> None:
    print()
    print(cor("  ╔" + "═" * 62 + "╗", "36"))
    print(cor("  ║", "36") + cor("C E L U L A R   U S B  ·  A D B".center(62), "1;36") + cor("║", "36"))
    print(cor("  ║", "36") + "detecta · informa · controla · diverte (um pouco)".center(62) + cor("║", "36"))
    print(cor("  ╚" + "═" * 62 + "╝", "36"))


def perguntar(mensagem: str):
    # Lê uma linha do usuário. Retorna None se o usuário cancelar (Ctrl+C/EOF).
    try:
        return input(mensagem).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None


# ---------------------------------------------------------------------------
# ADB (Android Debug Bridge)
# ---------------------------------------------------------------------------

@dataclass
class Resultado:
    codigo: int
    saida: str
    erro: str

    @property
    def ok(self) -> bool:
        return self.codigo == 0

    @property
    def texto(self) -> str:
        return (self.saida or self.erro).strip()


class ADB:
    def __init__(self, exe):
        self.exe = str(exe)

    def run(self, args, serial=None, timeout=30) -> Resultado:
        cmd = [self.exe]
        if serial:
            cmd += ["-s", serial]
        cmd += list(args)
        try:
            p = subprocess.run(
                cmd, capture_output=True, timeout=timeout,
                creationflags=CRIAR_FLAGS, stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            return Resultado(124, "", "tempo limite esgotado")
        except OSError as e:
            return Resultado(127, "", str(e))
        saida = p.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
        erro_txt = p.stderr.decode("utf-8", "replace").replace("\r\n", "\n")
        return Resultado(p.returncode, saida, erro_txt)

    def shell(self, comando: str, serial=None, timeout=30) -> Resultado:
        return self.run(["shell", comando], serial=serial, timeout=timeout)


def _adb_funciona(caminho) -> bool:
    try:
        p = subprocess.run(
            [str(caminho), "version"], capture_output=True, timeout=15,
            creationflags=CRIAR_FLAGS, stdin=subprocess.DEVNULL,
        )
        return p.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def procurar_adb():
    nomes = ["adb.exe", "adb"] if IS_WINDOWS else ["adb"]
    pastas = [BASE_DIR, BASE_DIR / "platform-tools"]
    for var in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        valor = os.environ.get(var)
        if valor:
            pastas += [Path(valor) / "platform-tools", Path(valor)]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        pastas.append(Path(local) / "Android" / "Sdk" / "platform-tools")
    for pasta in pastas:
        for nome in nomes:
            candidato = pasta / nome
            if candidato.is_file() and _adb_funciona(candidato):
                return str(candidato)
    achado = shutil.which("adb")
    if achado and _adb_funciona(achado):
        return achado
    return None


def baixar_platform_tools(destino: Path) -> bool:
    sistema = "windows" if IS_WINDOWS else ("darwin" if sys.platform == "darwin" else "linux")
    url = f"https://dl.google.com/android/repository/platform-tools-latest-{sistema}.zip"
    zip_path = destino / "platform-tools.zip"
    print(f"  Baixando {url} ...")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=180) as resp, open(zip_path, "wb") as f:
            shutil.copyfileobj(resp, f)
        print("  Extraindo...")
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(destino)
        if not IS_WINDOWS:
            for exe in (destino / "platform-tools").glob("*"):
                if exe.is_file():
                    exe.chmod(0o755)
        zip_path.unlink(missing_ok=True)
        return True
    except Exception as e:  # noqa: BLE001 — qualquer falha de rede/zip cai aqui
        print(erro(f"  Falha no download: {e}"))
        try:
            zip_path.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def obter_adb(caminho=None):
    if caminho:
        p = Path(caminho).expanduser().resolve()
        if not p.is_file():
            print(erro(f"ADB não encontrado em: {p}"))
            return None
        return ADB(p)
    achado = procurar_adb()
    if achado:
        return ADB(achado)
    print(aviso("ADB (Android Debug Bridge) não foi encontrado neste computador."))
    if sys.stdin.isatty():
        resp = perguntar("  Baixar automaticamente o platform-tools oficial do Google agora? [S/n] ")
        if resp is not None and resp.lower() in ("", "s", "sim", "y", "yes"):
            if baixar_platform_tools(BASE_DIR):
                achado = procurar_adb()
                if achado:
                    return ADB(achado)
    print(erro("Sem o ADB não é possível conversar com o celular."))
    print("  Baixe manualmente em: https://developer.android.com/tools/releases/platform-tools")
    print(f"  e descompacte a pasta platform-tools ao lado deste arquivo ({BASE_DIR}).")
    return None


def iniciar_servidor(adb: ADB) -> None:
    r = adb.run(["start-server"], timeout=60)
    if r.codigo != 0:
        print(aviso("Não consegui iniciar o servidor ADB: " + (r.erro or r.saida).strip()[:200]))


def listar_dispositivos(adb: ADB):
    r = adb.run(["devices", "-l"], timeout=20)
    if not r.saida.strip() and r.codigo != 0:
        print(erro(f"Falha ao executar o ADB: {(r.erro or r.saida).strip()}"))
        return []
    dispositivos = []
    for linha in r.saida.splitlines()[1:]:
        linha = linha.strip()
        if not linha or linha.startswith("*"):
            continue
        partes = linha.split()
        if len(partes) < 2:
            continue
        extras = {}
        for item in partes[2:]:
            if ":" in item:
                k, v = item.split(":", 1)
                extras[k] = v
        dispositivos.append({"serial": partes[0], "estado": partes[1], "modelo": extras.get("model", "")})
    return dispositivos


def escolher_dispositivo(prontos):
    if not sys.stdin.isatty():
        print(aviso(f"Vários celulares conectados; usando o primeiro ({prontos[0]['serial']}). Use --serial para escolher."))
        return prontos[0]["serial"]
    print(aviso("Mais de um celular conectado:"))
    for i, d in enumerate(prontos, 1):
        modelo = f" — {d['modelo']}" if d.get("modelo") else ""
        print(f"    {i}. {d['serial']}{modelo}")
    while True:
        resp = perguntar("  Qual usar? (número): ")
        if resp is None:
            return None
        if resp.isdigit() and 1 <= int(resp) <= len(prontos):
            return prontos[int(resp) - 1]["serial"]
        print(aviso("  Número inválido."))


def conectar(adb: ADB, serial=None, timeout=60, escolher=None, cancelar=None):
    # Detecta o celular e devolve o serial dele. timeout=0 espera para sempre.
    prazo = time.time() + timeout if timeout and timeout > 0 else None
    avisos = set()

    def avisar_uma_vez(chave, mensagem):
        if chave not in avisos:
            avisos.add(chave)
            print(mensagem)

    while True:
        if cancelar is not None and cancelar():
            print(aviso("Busca cancelada."))
            return None
        dispositivos = listar_dispositivos(adb)
        prontos = [d for d in dispositivos if d["estado"] == "device"]

        if serial:
            atual = next((d for d in dispositivos if d["serial"] == serial), None)
            if atual and atual["estado"] == "device":
                return serial
            if atual and atual["estado"] == "unauthorized":
                avisar_uma_vez("auth", aviso(
                    "Celular detectado, mas a depuração USB ainda não foi autorizada.\n"
                    "  Desbloqueie o celular e toque em 'Permitir' (marque 'Sempre permitir')."))
            elif atual:
                estado = atual["estado"]
                avisar_uma_vez("estado", aviso(f"O aparelho {serial} está '{estado}'. Aguardando..."))
            else:
                avisar_uma_vez("sumiu", aviso(f"Aparelho {serial} não encontrado. Conecte-o via USB e aguarde..."))
        else:
            if len(prontos) == 1:
                return prontos[0]["serial"]
            if len(prontos) > 1:
                return (escolher or escolher_dispositivo)(prontos)
            if any(d["estado"] == "unauthorized" for d in dispositivos):
                avisar_uma_vez("auth", aviso(
                    "Celular detectado, mas a depuração USB ainda não foi autorizada.\n"
                    "  Desbloqueie o celular e toque em 'Permitir' (marque 'Sempre permitir')."))
            elif any(d["estado"] == "offline" for d in dispositivos):
                avisar_uma_vez("offline", aviso(
                    "Aparelho 'offline'. Desconecte e reconecte o cabo USB (ou desligue/ligue a Depuração USB)."))
            elif not dispositivos and "conecte" not in avisos:
                avisos.add("conecte")
                print(cor("Aguardando celular...", "1;36"))
                print("  Conecte o celular via USB com a 'Depuração USB' ativada.")
                print("  (Configurações > Opções do desenvolvedor > Depuração USB)")
                print("  Dica: no primeiro uso, autorize a impressão digital RSA que aparece na tela do celular.")

        if prazo is not None and time.time() >= prazo:
            print(erro("Tempo esgotado: nenhum celular autorizado apareceu."))
            return None
        time.sleep(1)


# ---------------------------------------------------------------------------
# Informações do aparelho (modelo, resolução, DPI, bateria, armazenamento...)
# ---------------------------------------------------------------------------

STATUS_BATERIA = {
    "1": "desconhecido", "2": "carregando", "3": "descarregando",
    "4": "não está carregando", "5": "cheia",
}


@dataclass
class InfoCelular:
    serial: str = ""
    marca: str = "?"
    modelo: str = "?"
    android: str = "?"
    sdk: str = "?"
    abi: str = "?"
    build: str = "?"
    largura: int = 0
    altura: int = 0
    densidade: int = 0
    res_override: bool = False
    dens_override: bool = False
    nivel_bateria: str = "?"
    status_bateria: str = ""
    temp_bateria: str = ""
    armazenamento: str = "?"
    storage_pct: int = -1
    memoria: str = "?"
    ram_pct: int = -1
    ip_wifi: str = "?"
    operadora: str = "?"

    @property
    def bateria_pct(self) -> int:
        try:
            return int(self.nivel_bateria)
        except (TypeError, ValueError):
            return -1

    @property
    def tamanho_pol(self) -> float:
        if self.largura and self.altura and self.densidade:
            return ((self.largura ** 2 + self.altura ** 2) ** 0.5) / self.densidade
        return 0.0

    @property
    def largura_dp(self) -> int:
        return round(self.largura * 160 / self.densidade) if self.densidade else 0

    @property
    def altura_dp(self) -> int:
        return round(self.altura * 160 / self.densidade) if self.densidade else 0


def ler_props(adb: ADB, serial: str) -> dict:
    r = adb.shell("getprop", serial, timeout=30)
    props = {}
    for m in re.finditer(r"^\[(.+?)\]: \[(.*?)\]\s*$", r.saida, re.M):
        props[m.group(1)] = m.group(2)
    return props


def _ler_tamanho_tela(adb: ADB, serial: str):
    r = adb.shell("wm size", serial, timeout=20)
    fisico = override = None
    for linha in r.saida.splitlines():
        m = re.search(r"Physical size:\s*(\d+)x(\d+)", linha)
        if m:
            fisico = (int(m.group(1)), int(m.group(2)))
        m = re.search(r"Override size:\s*(\d+)x(\d+)", linha)
        if m:
            override = (int(m.group(1)), int(m.group(2)))
    if override:
        return override[0], override[1], True
    if fisico:
        return fisico[0], fisico[1], False
    return 0, 0, False


def _ler_densidade(adb: ADB, serial: str):
    r = adb.shell("wm density", serial, timeout=20)
    fisica = override = None
    for linha in r.saida.splitlines():
        m = re.search(r"Physical density:\s*(\d+)", linha)
        if m:
            fisica = int(m.group(1))
        m = re.search(r"Override density:\s*(\d+)", linha)
        if m:
            override = int(m.group(1))
    if override:
        return override, True
    if fisica:
        return fisica, False
    return 0, False


def _parse_dumpsys_bateria(texto: str) -> dict:
    dados = {}
    for linha in texto.splitlines():
        m = re.match(r"\s*([A-Za-z_][A-Za-z_ ]*?):\s*(.+?)\s*$", linha)
        if m:
            dados[m.group(1)] = m.group(2)
    return dados


def _ler_bateria(adb: ADB, serial: str) -> dict:
    r = adb.shell("dumpsys battery", serial, timeout=20)
    return _parse_dumpsys_bateria(r.saida)


def _ler_armazenamento(adb: ADB, serial: str):
    r = adb.shell("df -h /data", serial, timeout=20)
    for linha in reversed(r.saida.splitlines()):
        m = re.match(r"\s*\S+\s+(\S+)\s+(\S+)\s+(\S+)\s+(\d+)%\s+\S+\s*$", linha)
        if m:
            return f"{m.group(1)} no total, {m.group(3)} livres ({m.group(4)}% usado)", int(m.group(4))
    return "?", -1


def _ler_memoria(adb: ADB, serial: str):
    r = adb.shell("cat /proc/meminfo", serial, timeout=20)
    vals = {}
    for linha in r.saida.splitlines():
        m = re.match(r"(\w+):\s+(\d+)\s+kB", linha)
        if m:
            vals[m.group(1)] = int(m.group(2))
    total = vals.get("MemTotal")
    if not total:
        return "?", -1
    disponivel = vals.get("MemAvailable", vals.get("MemFree"))
    txt = f"{total / 1024 / 1024:.1f} GB no total"
    pct = -1
    if disponivel is not None:
        txt += f", {disponivel / 1024 / 1024:.1f} GB disponíveis"
        pct = round(100 * (total - disponivel) / total)
    return txt, pct


def _ler_ip(adb: ADB, serial: str) -> str:
    r = adb.shell("ip -f inet addr show wlan0", serial, timeout=15)
    m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", r.saida)
    if m:
        return m.group(1)
    r = adb.shell("ip route get 8.8.8.8", serial, timeout=15)
    m = re.search(r"src\s+(\d+\.\d+\.\d+\.\d+)", r.saida)
    return m.group(1) if m else "?"


def obter_info(adb: ADB, serial: str) -> InfoCelular:
    info = InfoCelular(serial=serial)
    props = ler_props(adb, serial)
    if props:
        marca = (props.get("ro.product.manufacturer") or props.get("ro.product.brand") or "?").strip()
        info.marca = marca[:1].upper() + marca[1:] if marca != "?" else marca
        info.modelo = (props.get("ro.product.marketname") or props.get("ro.product.model") or "?").strip()
        info.android = props.get("ro.build.version.release") or "?"
        info.sdk = props.get("ro.build.version.sdk") or "?"
        info.abi = props.get("ro.product.cpu.abi") or "?"
        info.build = props.get("ro.build.display.id") or props.get("ro.build.id") or "?"
        operadora = (props.get("gsm.operator.alpha") or props.get("gsm.sim.operator.alpha") or "").strip()
        info.operadora = operadora.split(",")[0].strip() or "?"
    info.largura, info.altura, info.res_override = _ler_tamanho_tela(adb, serial)
    info.densidade, info.dens_override = _ler_densidade(adb, serial)
    bateria = _ler_bateria(adb, serial)
    info.nivel_bateria = bateria.get("level", "?")
    info.status_bateria = STATUS_BATERIA.get(bateria.get("status", ""), bateria.get("status", ""))
    temp = bateria.get("temperature", "")
    if re.fullmatch(r"-?\d+", temp):
        info.temp_bateria = f"{int(temp) / 10:.1f} °C"
    info.armazenamento, info.storage_pct = _ler_armazenamento(adb, serial)
    info.memoria, info.ram_pct = _ler_memoria(adb, serial)
    info.ip_wifi = _ler_ip(adb, serial)
    return info


def _linhas_info(info: InfoCelular):
    if info.largura and info.altura:
        resolucao = f"{info.largura} x {info.altura} px"
        if info.res_override:
            resolucao += "  (resolução definida manualmente no aparelho)"
    else:
        resolucao = "?"
    if info.densidade:
        densidade = f"{info.densidade} dpi"
        if info.dens_override:
            densidade += "  (densidade definida manualmente no aparelho)"
    else:
        densidade = "?"
    if info.tamanho_pol:
        tela = f"{info.tamanho_pol:.2f} polegadas (diagonal)"
        tela_dp = f"{info.largura_dp} x {info.altura_dp} dp"
    else:
        tela = tela_dp = "?"
    bateria = f"{info.nivel_bateria}%"
    if info.status_bateria:
        bateria += f" — {info.status_bateria}"
    if info.temp_bateria:
        bateria += f" — {info.temp_bateria}"

    linhas = [
        ("Fabricante", info.marca),
        ("Modelo", info.modelo),
        ("Serial (ADB)", info.serial),
        ("Android", f"{info.android} (API {info.sdk})"),
        ("Build", info.build),
        ("Arquitetura", info.abi),
        ("Operadora", info.operadora),
        ("IP na rede", info.ip_wifi),
        ("Resolução", resolucao),
        ("Densidade (DPI)", densidade),
        ("Tamanho da tela", tela),
        ("Tela em dp", tela_dp),
        ("Bateria", bateria),
        ("Armazenamento", info.armazenamento),
        ("Memória RAM", info.memoria),
    ]
    return linhas


def imprimir_info(info: InfoCelular) -> None:
    titulo("Informações do aparelho")
    for rotulo, valor in _linhas_info(info):
        print(f"  {rotulo:<17}: {valor}")


def salvar_relatorio(info: InfoCelular) -> Path:
    # Salva as informações do aparelho num .txt (ao lado do script).
    destino = pasta_saida("relatorios")
    serial = re.sub(r"[^A-Za-z0-9_.-]+", "_", info.serial or "celular")
    caminho = destino / f"relatorio_{serial}_{time.strftime('%Y%m%d_%H%M%S')}.txt"
    linhas = [
        "CELULAR USB — relatório do aparelho",
        f"Gerado em: {time.strftime('%d/%m/%Y %H:%M:%S')}",
        "",
    ]
    linhas += [f"{rotulo}: {valor}" for rotulo, valor in _linhas_info(info)]
    caminho.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return caminho


# ---------------------------------------------------------------------------
# Apps, WhatsApp, screenshot, arquivos
# ---------------------------------------------------------------------------

APPS = {
    "whatsapp": ("com.whatsapp", "WhatsApp"),
    "whatsapp business": ("com.whatsapp.w4b", "WhatsApp Business"),
    "instagram": ("com.instagram.android", "Instagram"),
    "facebook": ("com.facebook.katana", "Facebook"),
    "messenger": ("com.facebook.orca", "Messenger"),
    "telegram": ("org.telegram.messenger", "Telegram"),
    "tiktok": ("com.zhiliaoapp.musically", "TikTok"),
    "youtube": ("com.google.android.youtube", "YouTube"),
    "chrome": ("com.android.chrome", "Chrome"),
    "spotify": ("com.spotify.music", "Spotify"),
    "netflix": ("com.netflix.mediaclient", "Netflix"),
    "gmail": ("com.google.android.gm", "Gmail"),
    "maps": ("com.google.android.apps.maps", "Google Maps"),
    "camera": ("@intent:android.media.action.STILL_IMAGE_CAMERA", "Câmera"),
    "configuracoes": ("com.android.settings", "Configurações"),
}

ALIASES_APP = {
    "zap": "whatsapp", "whats": "whatsapp", "wpp": "whatsapp",
    "insta": "instagram", "face": "facebook", "config": "configuracoes",
    "settings": "configuracoes", "configurações": "configuracoes",
    "cam": "camera", "foto": "camera", "fotos": "camera",
}

PASTAS_CELULAR = {
    "dcim": ("Fotos e vídeos (DCIM)", "/sdcard/DCIM"),
    "pictures": ("Imagens (Pictures)", "/sdcard/Pictures"),
    "download": ("Downloads", "/sdcard/Download"),
    "documents": ("Documentos", "/sdcard/Documents"),
    "music": ("Músicas", "/sdcard/Music"),
    "movies": ("Vídeos (Movies)", "/sdcard/Movies"),
    "whatsapp": ("WhatsApp (mensagens, fotos, áudios)", "/sdcard/Android/media/com.whatsapp/WhatsApp"),
    "tudo": ("Tudo de /sdcard (pode demorar e ocupar muito espaço)", "/sdcard"),
}


def resolver_app(entrada: str, itens=None):
    # Aceita número da lista, apelido (whatsapp, zap, insta...) ou pacote (com.whatsapp).
    itens = itens or list(APPS.items())
    e = (entrada or "").strip().lower()
    if not e:
        return None
    if e.isdigit():
        i = int(e) - 1
        return itens[i][1] if 0 <= i < len(itens) else None
    e = ALIASES_APP.get(e, e)
    if e in APPS:
        return APPS[e]
    if re.fullmatch(r"[a-z0-9_]+(\.[a-z0-9_]+)+", e):
        return (e, e)
    for chave, valor in itens:
        if e in chave or chave in e:
            return valor
    return None


def pacote_instalado(adb: ADB, serial: str, pacote: str):
    # True/False, ou None se não deu para falar com o celular.
    r = adb.shell("pm list packages " + shlex.quote(pacote), serial, timeout=30)
    if not r.ok and not r.saida.strip():
        return None
    return any(l.strip() == f"package:{pacote}" for l in r.saida.splitlines())


def abrir_app(adb: ADB, serial: str, pacote: str) -> bool:
    if pacote.startswith("@intent:"):
        r = adb.shell("am start -a " + pacote[len("@intent:"):], serial, timeout=20)
        saida = (r.saida + r.erro).strip()
        if r.ok and "Error" not in saida and "Exception" not in saida:
            print(ok("Aplicativo aberto no celular."))
            return True
        print(erro(f"Não consegui abrir: {saida[:200] or 'sem resposta do celular'}"))
        return False

    instalado = pacote_instalado(adb, serial, pacote)
    if instalado is None:
        print(erro("Não consegui falar com o celular. Ele ainda está conectado e desbloqueado?"))
        return False
    if not instalado:
        print(erro(f"O app {pacote} não está instalado neste celular."))
        return False

    # 1) Descobre a atividade principal e abre com am start
    componente = None
    r = adb.shell(
        "cmd package resolve-activity --brief -c android.intent.category.LAUNCHER " + shlex.quote(pacote),
        serial, timeout=20,
    )
    for linha in reversed(r.saida.splitlines()):
        linha = linha.strip()
        if "/" in linha and not linha.startswith("priority=") and "No activity" not in linha and "Error" not in linha:
            componente = linha
            break
    if componente:
        r = adb.shell("am start -n " + shlex.quote(componente), serial, timeout=30)
        saida = r.saida + r.erro
        if r.ok and "Error" not in saida and "Exception" not in saida:
            print(ok(f"App aberto: {pacote}"))
            return True

    # 2) Alternativa: monkey (abre pelo intent de launcher)
    r = adb.shell(
        f"monkey -p {shlex.quote(pacote)} -c android.intent.category.LAUNCHER 1", serial, timeout=30,
    )
    if "Events injected: 1" in r.saida or "Events injected: 1" in r.erro:
        print(ok(f"App aberto: {pacote}"))
        return True
    print(erro(f"Não consegui abrir {pacote}. Saída: {(r.texto or 'vazia')[:200]}"))
    return False


def abrir_conversa_whatsapp(adb: ADB, serial: str, numero: str, mensagem=None) -> bool:
    numero_limpo = re.sub(r"\D", "", numero or "")
    if len(numero_limpo) < 8:
        print(erro("Número inválido. Use DDI + DDD + número, ex.: 5511999999999"))
        return False
    instalado = False
    for pacote in (APPS["whatsapp"][0], APPS["whatsapp business"][0]):
        estado = pacote_instalado(adb, serial, pacote)
        if estado is None:
            print(erro("Não consegui falar com o celular. Ele ainda está conectado e desbloqueado?"))
            return False
        instalado = instalado or estado
    if not instalado:
        print(erro("O WhatsApp não está instalado neste celular."))
        return False

    url = f"https://wa.me/{numero_limpo}"
    if mensagem:
        url += "?text=" + urllib.parse.quote(mensagem, safe="")
    r = adb.shell("am start -a android.intent.action.VIEW -d " + shlex.quote(url), serial, timeout=30)
    saida = (r.saida + r.erro).strip()
    if r.ok and "Error" not in saida and "Exception" not in saida:
        print(ok("WhatsApp aberto na conversa."))
        if mensagem:
            print("  A mensagem já vai escrita na caixa de texto; é só tocar em enviar.")
        return True
    print(erro(f"Não consegui abrir a conversa: {saida[:200]}"))
    return False


def listar_apps(adb: ADB, serial: str, todos=False):
    r = adb.shell("pm list packages" + ("" if todos else " -3"), serial, timeout=40)
    if not r.ok and not r.saida.strip():
        print(erro(f"Não consegui listar os apps: {r.erro.strip()[:200]}"))
        return []
    return sorted({
        l.strip()[len("package:"):]
        for l in r.saida.splitlines()
        if l.strip().startswith("package:")
    })


def abrir_no_explorer(caminho) -> None:
    if IS_WINDOWS:
        try:
            os.startfile(str(caminho))  # type: ignore[attr-defined]
        except OSError:
            pass


def pasta_saida(nome: str) -> Path:
    base = BASE_DIR / "backup_celular"
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError:
        base = Path.cwd() / "backup_celular"
        base.mkdir(parents=True, exist_ok=True)
    destino = base / nome
    destino.mkdir(parents=True, exist_ok=True)
    return destino


def tirar_screenshot(adb: ADB, serial: str, abrir_pasta=True):
    destino = pasta_saida("screenshots")
    caminho = destino / f"{time.strftime('%Y%m%d_%H%M%S')}.png"
    cmd = [adb.exe, "-s", serial, "exec-out", "screencap", "-p"]
    try:
        with open(caminho, "wb") as f:
            p = subprocess.run(
                cmd, stdout=f, stderr=subprocess.PIPE, timeout=60,
                creationflags=CRIAR_FLAGS, stdin=subprocess.DEVNULL,
            )
    except (OSError, subprocess.SubprocessError) as e:
        print(erro(f"Falha ao tirar screenshot: {e}"))
        return None
    if p.returncode != 0 or not caminho.exists() or caminho.stat().st_size == 0:
        detalhe = p.stderr.decode("utf-8", "replace").strip()
        caminho.unlink(missing_ok=True)
        print(erro(f"Não consegui capturar a tela do celular. {detalhe[:200]}"))
        return None
    print(ok(f"Screenshot salvo em: {caminho}"))
    if abrir_pasta:
        abrir_no_explorer(destino)
    return caminho


def instalar_apk(adb: ADB, serial: str, arquivo: str) -> bool:
    caminho = Path(str(arquivo).strip().strip('"').strip("'")).expanduser()
    if not caminho.is_file():
        print(erro(f"Arquivo APK não encontrado: {caminho}"))
        return False
    print(f"Instalando {caminho.name} ... (se aparecer confirmação na tela do celular, aceite)")
    r = adb.run(["install", "-r", str(caminho)], serial=serial, timeout=600)
    saida = (r.saida + r.erro).strip()
    if r.ok and "Success" in saida:
        print(ok("APK instalado com sucesso."))
        return True
    print(erro(f"Falha na instalação: {saida[-400:] or 'sem resposta do celular'}"))
    return False


def _existe_remoto(adb: ADB, serial: str, caminho: str) -> bool:
    r = adb.shell(
        "if [ -e " + shlex.quote(caminho) + " ]; then echo SIM; else echo NAO; fi", serial, timeout=20,
    )
    return "SIM" in r.saida


def puxar_pasta(adb: ADB, serial: str, remoto: str, abrir_pasta=True, capturar=False):
    if not _existe_remoto(adb, serial, remoto):
        whatsapp_antigo = "/sdcard/WhatsApp"
        if remoto == PASTAS_CELULAR["whatsapp"][1] and _existe_remoto(adb, serial, whatsapp_antigo):
            remoto = whatsapp_antigo
        else:
            print(erro(f"A pasta {remoto} não existe neste aparelho."))
            return None
    nome_local = remoto.rstrip("/").split("/")[-1] or "celular"
    nome_local = re.sub(r"[^A-Za-z0-9_.-]+", "_", nome_local)
    destino_base = pasta_saida(time.strftime("%Y%m%d_%H%M%S") + "_" + nome_local)
    print(f"Puxando {remoto} -> {destino_base}")
    print("  (pode demorar bastante; não desconecte o cabo)")
    cmd = [adb.exe, "-s", serial, "pull", "-a", remoto, str(destino_base)]
    try:
        if capturar:
            r = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                               creationflags=CRIAR_FLAGS, stdin=subprocess.DEVNULL)
            for fluxo in (r.stdout, r.stderr):
                if fluxo:
                    print(fluxo, end="" if fluxo.endswith("\n") else "\n")
        else:
            r = subprocess.run(cmd, creationflags=CRIAR_FLAGS)
    except KeyboardInterrupt:
        print(aviso("Cancelado."))
        return None
    except OSError as e:
        print(erro(f"Falha ao chamar o adb: {e}"))
        return None
    if r.returncode != 0:
        print(erro("O adb pull terminou com erro. Veja as mensagens acima."))
        return None
    print(ok(f"Concluído! Arquivos salvos em: {destino_base}"))
    if abrir_pasta:
        abrir_no_explorer(destino_base)
    return destino_base


# ---------------------------------------------------------------------------
# Menus interativos
# ---------------------------------------------------------------------------

TEXTO_AVISO_PADRAO = "VOÇE FOI HAKEADO Kkkk"
TITULO_AVISO_PADRAO = "AVISO DO SISTEMA"


def enviar_notificacao(adb: ADB, serial: str, titulo: str, mensagem: str, tag: str = "aviso") -> bool:
    # Posta uma notificação no celular via 'cmd notification post'.
    base = ("cmd notification post -S bigtext -t " + shlex.quote(titulo) + " "
            + shlex.quote(tag) + " " + shlex.quote(mensagem))
    r = adb.shell(base, serial, timeout=20)
    saida = (r.saida + r.erro).lower()
    if r.ok and not any(t in saida for t in ("error", "exception", "unknown", "usage")):
        return True
    # Android mais antigo: tenta sem o estilo bigtext
    r = adb.shell(
        "cmd notification post -t " + shlex.quote(titulo) + " " + shlex.quote(tag) + " " + shlex.quote(mensagem),
        serial, timeout=20,
    )
    saida = (r.saida + r.erro).lower()
    return r.ok and not any(t in saida for t in ("error", "exception", "unknown", "usage"))


def avisar_celular(adb: ADB, serial: str, mensagem=None, titulo=None, vezes: int = 1) -> bool:
    # Manda uma notificação surpresa para o celular (padrão: VOÇE FOI HAKEADO Kkkk).
    mensagem = (mensagem or "").strip() or TEXTO_AVISO_PADRAO
    titulo = (titulo or "").strip() or TITULO_AVISO_PADRAO
    vezes = max(1, min(10, int(vezes or 1)))
    # Acende a tela antes, para a notificação já aparecer na tela de bloqueio
    adb.shell("input keyevent 224", serial, timeout=15)  # KEYCODE_WAKEUP
    enviadas = 0
    for i in range(vezes):
        if enviar_notificacao(adb, serial, titulo, mensagem, f"celular_usb_aviso_{i + 1}"):
            enviadas += 1
    if enviadas:
        # Abre a cortina de notificações para o aviso aparecer na hora (se estiver desbloqueado)
        adb.shell("cmd statusbar expand-notifications", serial, timeout=15)
        print(ok(f"Aviso enviado! ({enviadas}/{vezes} notificação(ões))"))
        print(f"  No celular deve aparecer: {cor(titulo, '1')} — {cor(mensagem, '1;33')}")
        print(cor("  (se a tela estiver bloqueada, o aviso aparece na tela de bloqueio)", "90"))
        return True
    # Fallback para Androids muito antigos: abre o compartilhamento já com o texto
    cmd = ("am start -a android.intent.action.SEND -t text/plain --es android.intent.extra.SUBJECT "
           + shlex.quote(titulo) + " --es android.intent.extra.TEXT " + shlex.quote(mensagem))
    r = adb.shell(cmd, serial, timeout=20)
    saida = (r.saida + r.erro).strip()
    if r.ok and "Error" not in saida and "Exception" not in saida:
        print(ok("Aviso enviado (abrindo a tela de compartilhamento com o texto no celular)."))
        return True
    print(erro(f"Não consegui enviar o aviso: {saida[:200] or 'sem resposta do celular'}"))
    return False


def gravar_tela(adb: ADB, serial: str, segundos: int = 10, abrir_pasta=True):
    segundos = max(1, min(180, int(segundos or 10)))
    remoto = "/sdcard/celular_usb_gravacao.mp4"
    adb.shell("rm -f " + remoto, serial, timeout=15)
    print(f"  Gravando a tela por {segundos}s... (Ctrl+C para parar antes)")
    try:
        r = adb.shell(f"screenrecord --time-limit {segundos} {remoto}", serial, timeout=segundos + 25)
        if not r.ok:
            print(aviso("screenrecord retornou erro: " + (r.erro or r.saida).strip()[:200]))
    except KeyboardInterrupt:
        print(aviso("Parando a gravação..."))
        try:
            adb.shell("pkill -INT screenrecord", serial, timeout=10)
        except KeyboardInterrupt:
            pass
        time.sleep(1.5)
    if not _existe_remoto(adb, serial, remoto):
        print(erro("A gravação não foi criada. O aparelho pode não suportar screenrecord."))
        return None
    destino = pasta_saida("videos") / f"gravacao_{time.strftime('%Y%m%d_%H%M%S')}.mp4"
    r = adb.run(["pull", remoto, str(destino)], serial=serial, timeout=600)
    adb.shell("rm -f " + remoto, serial, timeout=15)
    if not destino.is_file() or destino.stat().st_size == 0:
        print(erro("Não consegui puxar o vídeo: " + (r.erro or r.saida).strip()[:200]))
        return None
    print(ok(f"Vídeo salvo em: {destino}"))
    if abrir_pasta:
        abrir_no_explorer(destino.parent)
    return destino


def enviar_arquivo(adb: ADB, serial: str, arquivo: str, destino: str = "/sdcard/Download/") -> bool:
    caminho = Path(str(arquivo).strip().strip('"').strip("'")).expanduser()
    if not caminho.is_file():
        print(erro(f"Arquivo não encontrado no PC: {caminho}"))
        return False
    destino = (destino or "/sdcard/Download/").strip()
    if not destino.endswith("/"):
        destino += "/"
    alvo = destino + caminho.name
    print(f"  Enviando {caminho.name} ({caminho.stat().st_size / 1024 / 1024:.2f} MB) -> {alvo}")
    r = adb.run(["push", str(caminho), alvo], serial=serial, timeout=1800)
    saida = (r.saida + r.erro).strip()
    if r.ok and "error" not in saida.lower():
        print(ok(f"Arquivo enviado para {alvo}"))
        return True
    print(erro(f"Falha ao enviar: {saida[-300:] or 'sem resposta do celular'}"))
    return False


def desinstalar_app(adb: ADB, serial: str, pacote: str) -> bool:
    r = adb.run(["uninstall", pacote], serial=serial, timeout=120)
    saida = (r.saida + r.erro).strip()
    if "Success" in saida:
        print(ok(f"App desinstalado: {pacote}"))
        return True
    print(erro(f"Não consegui desinstalar {pacote}: {saida[-200:] or 'sem resposta do celular'}"))
    return False


# ---------------------------------------------------------------------------
# Extras do painel: link, configurações, mídia, apps, bateria, logcat, energia
# ---------------------------------------------------------------------------

CONFIGS_ANDROID = {
    "wifi": ("Wi-Fi", "android.settings.WIFI_SETTINGS", "redes e internet"),
    "bluetooth": ("Bluetooth", "android.settings.BLUETOOTH_SETTINGS", "parear dispositivos"),
    "som": ("Som e volume", "android.settings.SOUND_SETTINGS", "toques, notificações, mídia"),
    "tela": ("Tela e brilho", "android.settings.DISPLAY_SETTINGS", "brilho, papel de parede, descanso"),
    "bateria": ("Bateria", "android.settings.BATTERY_SAVER_SETTINGS", "economia de bateria"),
    "armazenamento": ("Armazenamento", "android.settings.INTERNAL_STORAGE_SETTINGS", "espaço ocupado e livre"),
    "apps": ("Aplicativos instalados", "android.settings.APPLICATION_SETTINGS", "gerenciar apps"),
    "data": ("Data e hora", "android.settings.DATE_SETTINGS", "relógio e fuso"),
    "localizacao": ("Localização", "android.settings.LOCATION_SOURCE_SETTINGS", "GPS e permissão"),
    "acessibilidade": ("Acessibilidade", "android.settings.ACCESSIBILITY_SETTINGS", "leitor de tela etc."),
    "seguranca": ("Segurança", "android.settings.SECURITY_SETTINGS", "bloqueio de tela, senhas"),
    "desenvolvedor": ("Opções do desenvolvedor", "android.settings.APPLICATION_DEVELOPMENT_SETTINGS", "depuração USB"),
}

ACOES_MIDIA = {
    "volume_mais": ("Aumentar volume", "24"),
    "volume_menos": ("Diminuir volume", "25"),
    "mudo": ("Silenciar (mudo)", "164"),
    "play": ("Play / Pausar", "85"),
    "proxima": ("Próxima faixa", "87"),
    "anterior": ("Faixa anterior", "88"),
    "parar": ("Parar de tocar", "86"),
}

ACOES_APP = {
    "parar": ("Forçar parada", "fecha o app na hora"),
    "limpar": ("Limpar dados", "apaga contas, cache e configurações do app"),
    "congelar": ("Congelar (desativar)", "o app some até você reativar"),
    "reativar": ("Reativar app", "volta a funcionar se estava congelado"),
}

MODOS_ENERGIA = {
    "normal": ("Reiniciar o celular", "reinício normal"),
    "recovery": ("Reiniciar no recovery", "modo de recuperação"),
    "bootloader": ("Reiniciar no bootloader", "modo fastboot"),
    "desligar": ("Desligar o celular", "desliga o aparelho"),
}

SAUDE_BATERIA = {
    "1": "desconhecida", "2": "boa", "3": "superaquecida", "4": "danificada",
    "5": "tensão alta demais", "6": "falha", "7": "muito fria",
}


def normalizar_url(texto: str):
    u = (texto or "").strip().strip('"').strip("'")
    if not u or any(c.isspace() for c in u):
        return None
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", u):
        if "." not in u:
            return None
        u = "https://" + u
    if not re.match(r"^https?://[^\s/$.?#][^\s]*$", u):
        return None
    return u


def abrir_link(adb: ADB, serial: str, url: str) -> bool:
    r = adb.shell("am start -a android.intent.action.VIEW -d " + shlex.quote(url), serial, timeout=20)
    saida = (r.saida + r.erro).strip()
    if r.ok and "Error" not in saida and "Exception" not in saida:
        print(ok(f"Link aberto no celular: {url}"))
        return True
    print(erro(f"Não consegui abrir o link: {saida[:200] or 'sem resposta do celular'}"))
    return False


def abrir_config_android(adb: ADB, serial: str, chave: str) -> bool:
    rotulo, acao, _dica = CONFIGS_ANDROID.get(chave, (None, None, None))
    if not acao:
        print(erro("Tela de configurações desconhecida."))
        return False
    r = adb.shell("am start -a " + acao, serial, timeout=20)
    saida = (r.saida + r.erro).strip()
    if r.ok and "Error" not in saida and "Exception" not in saida:
        print(ok(f"Configurações de {rotulo} abertas no celular."))
        return True
    print(erro(f"Não consegui abrir {rotulo}: {saida[:200] or 'sem resposta do celular'}"))
    return False


def enviar_midia(adb: ADB, serial: str, chave: str) -> bool:
    rotulo, codigo = ACOES_MIDIA.get(chave, (None, None))
    if not codigo:
        print(erro("Ação de mídia desconhecida."))
        return False
    return _resultado_input(adb.shell(f"input keyevent {codigo}", serial, timeout=20),
                            f"{rotulo} enviado.")


def forcar_parada(adb: ADB, serial: str, pacote: str) -> bool:
    return _resultado_input(adb.shell("am force-stop " + shlex.quote(pacote), serial, timeout=20),
                            f"{pacote} fechado à força.")


def limpar_dados_app(adb: ADB, serial: str, pacote: str) -> bool:
    r = adb.shell("pm clear " + shlex.quote(pacote), serial, timeout=40)
    saida = (r.saida + r.erro).strip()
    if r.ok and "Success" in saida:
        print(ok(f"Dados de {pacote} apagados."))
        return True
    print(erro(f"Não consegui limpar os dados de {pacote}: {saida[:200] or 'sem resposta do celular'}"))
    return False


def congelar_app(adb: ADB, serial: str, pacote: str) -> bool:
    r = adb.shell("pm disable-user --user 0 " + shlex.quote(pacote), serial, timeout=40)
    saida = (r.saida + r.erro).strip()
    if r.ok and "disabled" in saida.lower() and "Error" not in saida and "Exception" not in saida:
        print(ok(f"{pacote} congelado (desativado)."))
        return True
    print(erro(f"Não consegui congelar {pacote}: {saida[:200] or 'sem resposta do celular'}"))
    return False


def reativar_app(adb: ADB, serial: str, pacote: str) -> bool:
    r = adb.shell("pm enable " + shlex.quote(pacote), serial, timeout=40)
    saida = (r.saida + r.erro).strip()
    if r.ok and "enabled" in saida.lower() and "Error" not in saida and "Exception" not in saida:
        print(ok(f"{pacote} reativado."))
        return True
    print(erro(f"Não consegui reativar {pacote}: {saida[:200] or 'sem resposta do celular'}"))
    return False


def detalhes_bateria(adb: ADB, serial: str) -> bool:
    r = adb.shell("dumpsys battery", serial, timeout=20)
    if not r.ok and not r.saida.strip():
        print(erro("Não consegui ler a bateria: "
                   + ((r.erro or r.saida).strip()[:200] or "sem resposta do celular")))
        return False
    dados = _parse_dumpsys_bateria(r.saida)
    if not dados:
        print(erro("O celular não retornou os dados da bateria."))
        return False
    linhas = []
    nivel = dados.get("level")
    escala = dados.get("scale", "100")
    if nivel is not None:
        extra = ""
        if nivel.isdigit() and escala.isdigit() and int(escala) > 0:
            pct = round(int(nivel) * 100 / int(escala))
            extra = f" ({pct}%)" if str(pct) != nivel else "%"
        linhas.append(("Nível", f"{nivel}{extra}"))
    if "status" in dados:
        linhas.append(("Status", STATUS_BATERIA.get(dados["status"], dados["status"])))
    if "health" in dados:
        linhas.append(("Saúde", SAUDE_BATERIA.get(dados["health"], dados["health"])))
    if "temperature" in dados:
        temp = dados["temperature"]
        if re.fullmatch(r"-?\d+", temp):
            linhas.append(("Temperatura", f"{int(temp) / 10:.1f} °C"))
        else:
            linhas.append(("Temperatura", temp))
    if "voltage" in dados:
        volt = dados["voltage"]
        if volt.isdigit():
            linhas.append(("Tensão", f"{int(volt) / 1000:.2f} V ({volt} mV)"))
        else:
            linhas.append(("Tensão", volt))
    if "technology" in dados:
        linhas.append(("Tecnologia", dados["technology"]))
    if "present" in dados:
        linhas.append(("Presente", "sim" if dados["present"].lower() == "true" else "não"))
    fontes = []
    for chave, rotulo in (("AC powered", "tomada"), ("USB powered", "USB"),
                          ("Wireless powered", "sem fio")):
        if dados.get(chave, "").lower() == "true":
            fontes.append(rotulo)
    if fontes:
        linhas.append(("Carregando por", ", ".join(fontes)))
    elif "status" in dados:
        linhas.append(("Carregando por", "nenhuma fonte"))
    if dados.get("charge counter", "").isdigit():
        linhas.append(("Carga armazenada", f"{int(dados['charge counter']) / 1000:.0f} mAh"))
    if re.fullmatch(r"-?\d+", dados.get("current now", "")):
        linhas.append(("Corrente agora", f"{int(dados['current now']) / 1000:.0f} mA"))
    print("── Bateria do celular ──")
    for rotulo, valor in linhas:
        print(f"  {rotulo:<18}: {valor}")
    return True


def capturar_logcat(adb: ADB, serial: str, linhas: int = 150) -> bool:
    r = adb.shell(f"logcat -d -t {linhas}", serial, timeout=40)
    saida = r.saida.strip("\n")
    if not r.ok or not saida.strip():
        r2 = adb.shell(f"logcat -d | tail -n {linhas}", serial, timeout=40)
        if r2.ok and r2.saida.strip():
            r, saida = r2, r2.saida.strip("\n")
    if not saida.strip():
        detalhe = (r.erro or r.saida).strip()[:200] or "sem resposta do celular"
        print(erro(f"Não consegui ler o logcat: {detalhe}"))
        return False
    total = len(saida.splitlines())
    try:
        destino = pasta_saida("logs") / f"logcat_{time.strftime('%Y%m%d_%H%M%S')}.txt"
        destino.write_text(saida + "\n", encoding="utf-8")
        print(ok(f"Logcat capturado: {total} linha(s)."))
        print(f"  Salvo em: {destino}")
    except OSError as exc:
        print(aviso(f"Logcat capturado ({total} linhas), mas não deu pra salvar o arquivo: {exc}"))
    print()
    print(saida)
    return True


def reiniciar_aparelho(adb: ADB, serial: str, modo: str) -> bool:
    if modo == "desligar":
        r = adb.shell("svc power shutdown", serial, timeout=15)
        saida = (r.saida + r.erro).strip()
        if r.ok and not any(x in saida.lower() for x in ("error", "exception", "not found")):
            print(ok("Celular desligando..."))
            return True
        r2 = adb.run(["reboot", "-p"], serial=serial, timeout=15)
        saida2 = (r2.saida + r2.erro).strip()
        if r2.ok and not any(x in saida2.lower() for x in ("error", "exception")):
            print(ok("Celular desligando..."))
            return True
        print(erro(f"Não consegui desligar: {saida2 or saida or 'sem resposta do celular'}"))
        return False
    if modo not in MODOS_ENERGIA:
        print(erro("Modo de reinício desconhecido."))
        return False
    args = ["reboot"] + ([] if modo == "normal" else [modo])
    r = adb.run(args, serial=serial, timeout=20)
    saida = (r.saida + r.erro).strip()
    if r.ok and not any(x in saida.lower() for x in ("error", "exception")):
        mensagens = {
            "normal": "Celular reiniciando...",
            "recovery": "Celular reiniciando no modo recovery...",
            "bootloader": "Celular reiniciando no bootloader (fastboot)...",
        }
        print(ok(mensagens[modo]))
        print("  O celular pode sumir do USB por um tempo; depois é só reconectar.")
        return True
    print(erro(f"O celular recusou o comando: {saida[:200] or 'sem resposta do celular'}"))
    return False


TECLAS = {
    "home": ("3", "Início"), "inicio": ("3", "Início"), "início": ("3", "Início"),
    "back": ("4", "Voltar"), "voltar": ("4", "Voltar"),
    "enter": ("66", "Enter"),
    "power": ("26", "Ligar/desligar tela"),
    "volume+": ("24", "Aumentar volume"), "volume-": ("25", "Diminuir volume"),
    "recentes": ("187", "Apps recentes"), "menu": ("82", "Menu"),
    "camera": ("27", "Botão da câmera"), "play": ("85", "Play/Pause"),
}


def mostrar_cabecalho(serial: str, info: InfoCelular) -> None:
    print()
    print(cor("  ╔" + "═" * 62 + "╗", "36"))
    linha = f" {info.marca} {info.modelo}  ·  Android {info.android} "
    print(cor("  ║", "36") + cor(linha.center(62)[:62], "1") + cor("║", "36"))
    print(cor("  ╚" + "═" * 62 + "╝", "36"))

    if info.largura and info.altura:
        tela = f"{info.largura}x{info.altura} px · {info.densidade} dpi"
        if info.tamanho_pol:
            tela += f' · {info.tamanho_pol:.2f}" · {info.largura_dp}x{info.altura_dp} dp'
    else:
        tela = "?"
    print(f"  {cor('Tela', '1;36')}     {tela}")

    pct = info.bateria_pct
    detalhes = "".join([
        f"  {info.status_bateria}" if info.status_bateria else "",
        f"  {info.temp_bateria}" if info.temp_bateria else "",
    ])
    print(f"  {cor('Bateria', '1;36')}  {barra(pct / 100 if pct >= 0 else None)}  {info.nivel_bateria}%{cor(detalhes, '90')}")

    if info.storage_pct >= 0:
        print(f"  {cor('Storage', '1;36')}  {barra(info.storage_pct / 100)}  {info.storage_pct}%  {cor(info.armazenamento, '90')}")
    else:
        print(f"  {cor('Storage', '1;36')}  {info.armazenamento}")

    if info.ram_pct >= 0:
        print(f"  {cor('RAM', '1;36')}      {barra(info.ram_pct / 100)}  {info.ram_pct}%  {cor(info.memoria, '90')}")
    else:
        print(f"  {cor('RAM', '1;36')}      {info.memoria}")

    print(f"  {cor('Serial', '1;36')}   {serial}   {cor('·  USB / ADB conectado', '32')}")
    print(cor("  " + "─" * 62, "36"))


def mostrar_menu() -> None:
    secao("APARELHO")
    opcao(1, "Painel completo do aparelho", "(resolução, DPI, bateria, RAM...)")
    opcao(2, "Abrir aplicativo", "(WhatsApp, Instagram, Câmera...)")
    opcao(3, "Abrir conversa no WhatsApp", "(com mensagem opcional)")
    opcao(4, "Listar aplicativos instalados")
    secao("TELA & CONTROLE")
    opcao(5, "Tirar screenshot da tela", "(salva no PC)")
    opcao(6, "Controlar a tela", "(tocar, deslizar, digitar, teclas)")
    opcao(7, "Gravar vídeo da tela", "(screenrecord)")
    secao("ARQUIVOS & APPS")
    opcao(8, "Puxar arquivos do celular", "(fotos, WhatsApp, tudo...)")
    opcao(9, "Enviar arquivo do PC para o celular")
    opcao(10, "Instalar APK no celular")
    opcao(11, "Desinstalar aplicativo")
    secao("ZOEIRA & AVANÇADO")
    opcao(12, "Avisar celular", '(manda "VOÇE FOI HAKEADO Kkkk" de notificação)')
    opcao(13, "Comando shell/ADB personalizado")
    opcao(14, "Trocar de aparelho / reconectar")
    secao("EXTRAS")
    opcao(15, "Abrir link no celular", "(página no navegador do aparelho)")
    opcao(16, "Abrir configurações do Android", "(Wi-Fi, Bluetooth, som, bateria...)")
    opcao(17, "Volume e mídia", "(aumentar, diminuir, mudo, play/pause...)")
    opcao(18, "Gerenciar aplicativos", "(forçar parada, limpar dados, congelar)")
    opcao(19, "Bateria em detalhes", "(saúde, tensão, temperatura...)")
    opcao(20, "Ver logcat do celular", "(salva as últimas linhas em backup_celular/logs)")
    opcao(21, "Reiniciar / desligar aparelho", "(normal, recovery, bootloader)")
    opcao(22, "Salvar relatório do aparelho", "(gera um .txt com tudo)")
    secao("VISUAL & ANIMAÇÕES")
    opcao(23, "Personalizar interface", "(tema, fundo, som, risada...)")
    opcao(24, "Temas & cores", "(Sangue, Neon, Matrix, Ouro...)")
    opcao(25, "Efeitos de fundo & 3D", "(brasas, matrix, estrelas, aura...)")
    opcao(26, "Animações & 3D", "(rir, dançar, sono, giro 360°...)")
    opcao(27, "Moldura das janelas", "(cmd, Redonda, Bloco, Dupla)")
    print()
    opcao(0, "Sair")


def pedir_int(mensagem: str):
    valor = perguntar(mensagem)
    if valor is None:
        return None
    valor = valor.strip()
    if not re.fullmatch(r"-?\d+", valor):
        print(erro("Digite um número inteiro."))
        return None
    return int(valor)


def _resultado_input(r: Resultado, mensagem_ok: str) -> bool:
    saida = (r.saida + r.erro).strip()
    if r.ok and "Exception" not in saida and "Error" not in saida:
        print(ok(mensagem_ok))
        return True
    print(erro(f"Falhou: {saida[:200] or 'sem resposta do celular'}"))
    return False


def menu_controle(adb: ADB, serial: str, info: InfoCelular) -> None:
    while True:
        print(f"\n  Controle do celular — tela {info.largura}x{info.altura} px")
        print("    1. Tocar em um ponto (x, y)")
        print("    2. Deslizar (x1,y1 -> x2,y2)")
        print("    3. Digitar texto")
        print("    4. Apertar uma tecla (home, back, enter, power, volume+, volume-, recentes)")
        print("    0. Voltar")
        op = perguntar("  Opção: ")
        if op is None or op in ("0", ""):
            return
        if op == "1":
            x = pedir_int("  x: ")
            if x is None:
                continue
            y = pedir_int("  y: ")
            if y is None:
                continue
            _resultado_input(adb.shell(f"input tap {x} {y}", serial), f"Toque em ({x}, {y}) enviado.")
        elif op == "2":
            valores = []
            for rotulo in ("  x inicial: ", "  y inicial: ", "  x final: ", "  y final: "):
                v = pedir_int(rotulo)
                if v is None:
                    break
                valores.append(v)
            if len(valores) < 4:
                continue
            duracao = pedir_int("  Duração em ms (Enter = 300): ")
            cmd = f"input swipe {valores[0]} {valores[1]} {valores[2]} {valores[3]} {duracao if duracao else 300}"
            _resultado_input(adb.shell(cmd, serial), "Deslize enviado.")
        elif op == "3":
            texto = perguntar("  Texto (melhor sem acentos; espaços são aceitos): ")
            if not texto:
                continue
            escapado = texto.replace(" ", "%s")
            _resultado_input(adb.shell("input text " + shlex.quote(escapado), serial), "Texto digitado.")
        elif op == "4":
            nome = perguntar("  Tecla: ")
            if not nome:
                continue
            nome = nome.strip().lower()
            if nome in TECLAS:
                codigo, rotulo = TECLAS[nome]
                _resultado_input(adb.shell(f"input keyevent {codigo}", serial), f"Tecla {rotulo} pressionada.")
            elif nome.isdigit():
                _resultado_input(adb.shell(f"input keyevent {nome}", serial), f"Keyevent {nome} enviado.")
            else:
                print(erro("Tecla desconhecida. Use: " + ", ".join(sorted({k for k in TECLAS if not k.startswith('in')}))))
        else:
            print(aviso("Opção inválida."))


def menu_abrir_app(adb: ADB, serial: str) -> None:
    itens = list(APPS.items())
    print("\n  Aplicativos disponíveis:")
    for i, (_chave, (_pacote, nome)) in enumerate(itens, 1):
        print(f"    {i:>2}. {nome}")
    resp = perguntar("\n  Digite o número, o nome ou o pacote do app: ")
    if not resp:
        return
    escolha = resolver_app(resp, itens)
    if not escolha:
        print(erro("Não conheço esse app. Tente o pacote Android, ex.: com.whatsapp"))
        return
    abrir_app(adb, serial, escolha[0])


def menu_whatsapp(adb: ADB, serial: str) -> None:
    print()
    numero = perguntar("  Número com DDI + DDD (ex.: 5511999999999): ")
    if not numero:
        return
    mensagem = perguntar("  Mensagem inicial (opcional — Enter para nenhuma): ")
    if mensagem is None:
        return
    abrir_conversa_whatsapp(adb, serial, numero, mensagem or None)


def menu_listar_apps(adb: ADB, serial: str) -> None:
    resp = perguntar("\n  Incluir também os apps do sistema? [s/N] ")
    if resp is None:
        return
    todos = resp.strip().lower() in ("s", "sim", "y", "yes")
    pacotes = listar_apps(adb, serial, todos=todos)
    if not pacotes:
        return
    titulo("Apps do sistema" if todos else "Apps instalados pelo usuário")
    for p in pacotes:
        print("  " + p)
    print(f"\n  Total: {len(pacotes)} app(s).")


def menu_puxar(adb: ADB, serial: str) -> None:
    chaves = list(PASTAS_CELULAR.keys())
    print("\n  O que puxar do celular para o PC?")
    for i, chave in enumerate(chaves, 1):
        print(f"    {i}. {PASTAS_CELULAR[chave][0]}")
    print(f"    {len(chaves) + 1}. Outro caminho do celular (ex.: /sdcard/Download/contratos)")
    print("    0. Voltar")
    op = perguntar("  Opção: ")
    if op is None or op in ("", "0"):
        return
    if not op.isdigit():
        print(erro("Opção inválida."))
        return
    indice = int(op)
    if 1 <= indice <= len(chaves):
        chave = chaves[indice - 1]
        remoto = PASTAS_CELULAR[chave][1]
        if chave == "tudo":
            conf = perguntar(aviso(
                "  Isso copia TODO o armazenamento interno (fotos, vídeos, downloads, WhatsApp...).\n"
                "  Pode demorar bastante e ocupar muito espaço. Continuar? [s/N] "))
            if not conf or conf.strip().lower() not in ("s", "sim", "y", "yes"):
                return
    elif indice == len(chaves) + 1:
        remoto = perguntar("  Caminho no celular: ")
        if not remoto:
            return
        remoto = remoto.strip()
    else:
        print(erro("Opção inválida."))
        return
    puxar_pasta(adb, serial, remoto)


def menu_instalar_apk(adb: ADB, serial: str) -> None:
    caminho = perguntar("\n  Caminho do arquivo .apk (pode arrastar o arquivo para esta janela): ")
    if not caminho:
        return
    instalar_apk(adb, serial, caminho)


def menu_avisar(adb: ADB, serial: str) -> None:
    titulo("Avisar celular  ·  notificação surpresa")
    print(f'  Mensagem padrão: {cor(TEXTO_AVISO_PADRAO, "1;33")}')
    mensagem = perguntar("  Mensagem (Enter = padrão): ")
    if mensagem is None:
        return
    titulo_msg = perguntar("  Título da notificação (Enter = padrão): ")
    if titulo_msg is None:
        return
    qtd = perguntar("  Quantas notificações? (1 a 10, Enter = 1): ")
    if qtd is None:
        return
    vezes = int(qtd) if qtd.isdigit() else 1
    avisar_celular(adb, serial, mensagem or None, titulo_msg or None, vezes)


def menu_gravar(adb: ADB, serial: str) -> None:
    print()
    seg = perguntar("  Quantos segundos gravar? (1 a 180, Enter = 10): ")
    if seg is None:
        return
    segundos = int(seg) if seg.isdigit() else 10
    gravar_tela(adb, serial, segundos)


def menu_enviar(adb: ADB, serial: str) -> None:
    print()
    arquivo = perguntar("  Caminho do arquivo no PC (pode arrastar para a janela): ")
    if not arquivo:
        return
    destino = perguntar("  Pasta no celular (Enter = /sdcard/Download/): ")
    if destino is None:
        return
    enviar_arquivo(adb, serial, arquivo, destino or "/sdcard/Download/")


def menu_desinstalar(adb: ADB, serial: str) -> None:
    print()
    resp = perguntar("  Nome, número (veja na opção 2) ou pacote do app: ")
    if not resp:
        return
    escolha = resolver_app(resp)
    if not escolha or escolha[0].startswith("@intent:"):
        print(erro("App não reconhecido. Informe o pacote Android, ex.: com.whatsapp"))
        return
    pacote, nome = escolha
    conf = perguntar(aviso(f"  Desinstalar {nome} ({pacote})? Os dados desse app serão apagados. [s/N] "))
    if not conf or conf.strip().lower() not in ("s", "sim", "y", "yes"):
        return
    desinstalar_app(adb, serial, pacote)


def menu_shell(adb: ADB, serial: str) -> None:
    titulo("Comando shell no celular")
    print("  Exemplos: wm size  •  getprop ro.product.model  •  ls /sdcard")
    print("  Digite 'sair' para voltar ao menu.")
    while True:
        comando = perguntar("\n  celular> ")
        if comando is None or comando.strip().lower() in ("sair", "exit", "voltar"):
            return
        if not comando.strip():
            continue
        r = adb.shell(comando, serial, timeout=60)
        if r.saida:
            print(r.saida, end="" if r.saida.endswith("\n") else "\n")
        if r.erro.strip():
            print(r.erro, end="" if r.erro.endswith("\n") else "\n", file=sys.stderr)
        if not r.ok and not r.saida.strip() and not r.erro.strip():
            print(erro(f"O comando falhou (código {r.codigo})."))


def menu_link(adb: ADB, serial: str) -> None:
    titulo("Abrir link no celular")
    bruto = perguntar("  Link (ex.: exemplo.com ou https://exemplo.com): ")
    if bruto is None:
        return
    url = normalizar_url(bruto)
    if not url:
        print(erro("Link inválido. Use algo como https://exemplo.com"))
        return
    abrir_link(adb, serial, url)


def _escolher_em_lista(titulo_tela: str, itens) -> str:
    # Mostra itens [(chave, rotulo, dica)] numerados e devolve a chave escolhida.
    print()
    titulo(titulo_tela)
    for i, (_chave, rotulo, dica) in enumerate(itens, 1):
        extra = f"  ({dica})" if dica else ""
        print(f"  {cor(f'{i:>2}', '1;36')}. {rotulo}{cor(extra, '90')}")
    print("   0. Voltar")
    escolha = perguntar("\n  Opção: ")
    if escolha is None:
        return "0"
    escolha = escolha.strip()
    if not escolha:
        return "0"
    if escolha in ("0", "sair", "q"):
        return "0"
    if escolha.isdigit() and 1 <= int(escolha) <= len(itens):
        return itens[int(escolha) - 1][0]
    print(aviso("Opção inválida."))
    return "0"


def menu_config(adb: ADB, serial: str) -> None:
    itens = [(chave, rotulo, dica) for chave, (rotulo, _acao, dica) in CONFIGS_ANDROID.items()]
    escolha = _escolher_em_lista("Abrir configurações do Android", itens)
    if escolha != "0":
        abrir_config_android(adb, serial, escolha)


def menu_volume(adb: ADB, serial: str) -> None:
    while True:
        itens = [(chave, rotulo, f"keyevent {codigo}")
                 for chave, (rotulo, codigo) in ACOES_MIDIA.items()]
        escolha = _escolher_em_lista("Volume e mídia do celular", itens)
        if escolha == "0":
            return
        enviar_midia(adb, serial, escolha)


def _pedir_app(adb: ADB, serial: str, acao_rotulo: str):
    print("  Apps conhecidos: " + ", ".join(chave for chave in APPS if not APPS[chave][0].startswith("@intent:")))
    resp = perguntar(f"  App para {acao_rotulo.lower()} (nome, apelido ou pacote): ")
    if not resp or not resp.strip():
        return None
    escolhido = resolver_app(resp)
    if not escolhido or escolhido[0].startswith("@intent:"):
        print(erro("App não reconhecido. Informe o pacote Android, ex.: com.spotify.music"))
        return None
    return escolhido


def menu_gerenciar_apps(adb: ADB, serial: str) -> None:
    itens = [(chave, rotulo, dica) for chave, (rotulo, dica) in ACOES_APP.items()]
    acao = _escolher_em_lista("Gerenciar aplicativos", itens)
    if acao == "0":
        return
    rotulo_acao = ACOES_APP[acao][0]
    escolhido = _pedir_app(adb, serial, rotulo_acao)
    if not escolhido:
        return
    pacote, nome = escolhido
    if acao == "limpar":
        conf = perguntar(aviso(f"  Limpar os dados de {nome} ({pacote})? Contas e cache serão apagados. [s/N] "))
        if not conf or conf.strip().lower() not in ("s", "sim", "y", "yes"):
            return
        limpar_dados_app(adb, serial, pacote)
    elif acao == "congelar":
        conf = perguntar(aviso(f"  Congelar {nome} ({pacote})? O app some até você reativar. [s/N] "))
        if not conf or conf.strip().lower() not in ("s", "sim", "y", "yes"):
            return
        congelar_app(adb, serial, pacote)
    elif acao == "parar":
        forcar_parada(adb, serial, pacote)
    elif acao == "reativar":
        reativar_app(adb, serial, pacote)


def menu_bateria(adb: ADB, serial: str) -> None:
    print()
    detalhes_bateria(adb, serial)


def menu_logcat(adb: ADB, serial: str) -> None:
    print()
    capturar_logcat(adb, serial)


def menu_energia(adb: ADB, serial: str) -> None:
    itens = [(modo, rotulo, dica) for modo, (rotulo, dica) in MODOS_ENERGIA.items()]
    escolha = _escolher_em_lista("Reiniciar / desligar aparelho", itens)
    if escolha == "0":
        return
    rotulo = MODOS_ENERGIA[escolha][0]
    conf = perguntar(aviso(f"  {rotulo}? O celular vai desconectar do USB. [s/N] "))
    if not conf or conf.strip().lower() not in ("s", "sim", "y", "yes"):
        return
    reiniciar_aparelho(adb, serial, escolha)


def menu_relatorio(adb: ADB, serial: str, info: InfoCelular) -> InfoCelular:
    nova = obter_info(adb, serial)
    caminho = salvar_relatorio(nova)
    imprimir_info(nova)
    print()
    print(ok(f"Relatório salvo em: {caminho}"))
    return nova


# ---------------------------------------------------------------------------
# Interface em tela cheia: fundo preto + caveira 3D em pontos + menu
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Interface TUI — fundo preto minimalista + caveira 3D em pontos (braille)
# ---------------------------------------------------------------------------

ITENS_MENU = [
    # (id, seção, rótulo, dica)
    (1, "APARELHO", "Painel do aparelho", "resolução, DPI, bateria, RAM..."),
    (2, "APARELHO", "Abrir aplicativo", "WhatsApp, Instagram, Câmera..."),
    (3, "APARELHO", "Conversa no WhatsApp", "com mensagem opcional"),
    (4, "APARELHO", "Listar aplicativos instalados", ""),
    (5, "TELA & CONTROLE", "Tirar screenshot", "salva no PC"),
    (6, "TELA & CONTROLE", "Controlar a tela", "tocar, deslizar, digitar, teclas"),
    (7, "TELA & CONTROLE", "Gravar vídeo da tela", "screenrecord"),
    (8, "ARQUIVOS & APPS", "Puxar arquivos do celular", "fotos, WhatsApp, tudo..."),
    (9, "ARQUIVOS & APPS", "Enviar arquivo para o celular", "PC → /sdcard/Download"),
    (10, "ARQUIVOS & APPS", "Instalar APK", ""),
    (11, "ARQUIVOS & APPS", "Desinstalar aplicativo", ""),
    (12, "ZOEIRA & AVANÇADO", "Avisar celular", '"VOÇE FOI HAKEADO Kkkk"'),
    (13, "ZOEIRA & AVANÇADO", "Comando shell / ADB", ""),
    (14, "ZOEIRA & AVANÇADO", "Trocar de aparelho / reconectar", ""),
    (15, "EXTRAS", "Abrir link no celular", "manda o navegador abrir a página"),
    (16, "EXTRAS", "Abrir configurações do Android", "Wi-Fi, Bluetooth, som, bateria..."),
    (17, "EXTRAS", "Volume e mídia", "aumentar, diminuir, mudo, play/pause..."),
    (18, "EXTRAS", "Gerenciar aplicativos", "forçar parada, limpar dados, congelar"),
    (19, "EXTRAS", "Bateria em detalhes", "saúde, tensão, temperatura..."),
    (20, "EXTRAS", "Ver logcat do celular", "últimas linhas do log (salva no PC)"),
    (21, "EXTRAS", "Reiniciar / desligar aparelho", "normal, recovery, bootloader..."),
    (22, "EXTRAS", "Salvar relatório do aparelho", "gera um .txt com tudo"),
    (23, "VISUAL & ANIMAÇÕES", "Personalizar interface", "tema, fundo, som, risada..."),
    (24, "VISUAL & ANIMAÇÕES", "Temas & cores", "Sangue, Neon, Matrix, Ouro..."),
    (25, "VISUAL & ANIMAÇÕES", "Efeitos de fundo & 3D", "brasas, matrix, estrelas, aura..."),
    (26, "VISUAL & ANIMAÇÕES", "Animações & 3D", "rir, dançar, sono, giro 360°..."),
    (27, "VISUAL & ANIMAÇÕES", "Moldura das janelas", "cmd, Redonda, Bloco, Dupla"),
    (0, None, "Sair", ""),
]

# Paletas 256 cores (índices ANSI) — do escuro para o claro
PALETA_OSSO = [234, 235, 237, 238, 240, 242, 244, 247, 250, 253, 255]
PALETA_CHIFRE = [52, 88, 124, 160, 196, 196, 203, 210, 217, 224, 231]
PALETA_CAPUZ = [17, 18, 18, 19, 25, 25, 26, 54, 60, 61, 67]
PALETA_CAVEIRA = [235, 236, 238, 239, 240, 242, 244, 246, 248, 250, 253]
PALETA_CODIGO = [22, 28, 34, 40, 40, 46, 46, 82, 118]

FAM_OSSO, FAM_CHIFRE, FAM_CAPUZ, FAM_CAVEIRA = 0, 1, 2, 3

# Cores de interface
COR_FUNDO = 16
COR_BRANCO = 231
COR_TEXTO = 252
COR_SUAVE = 247
COR_DIM = 240
COR_LINHA = 237
COR_VERMELHO = 196
COR_VERMELHO_ESCURO = 160
COR_VERDE = 46

# Temas visuais (só mudam a cor da interface; a caveira continua a mesma)
TEMAS_UI = (
    {"nome": "Sangue", "desc": "vermelho clássico", "acento": 196, "acento_escuro": 160,
     "acento_profundo": 88, "secao": 203, "brilho": 231},
    {"nome": "Neon", "desc": "magenta elétrico", "acento": 201, "acento_escuro": 164,
     "acento_profundo": 90, "secao": 213, "brilho": 231},
    {"nome": "Fogo", "desc": "laranja das brasas", "acento": 208, "acento_escuro": 166,
     "acento_profundo": 94, "secao": 214, "brilho": 231},
    {"nome": "Matrix", "desc": "verde hacker", "acento": 46, "acento_escuro": 34,
     "acento_profundo": 22, "secao": 82, "brilho": 231},
    {"nome": "Gelo", "desc": "azul gelado", "acento": 51, "acento_escuro": 37,
     "acento_profundo": 24, "secao": 80, "brilho": 231},
    {"nome": "Roxo", "desc": "violeta sombrio", "acento": 141, "acento_escuro": 98,
     "acento_profundo": 54, "secao": 177, "brilho": 231},
    {"nome": "Ouro", "desc": "dourado luxuoso", "acento": 220, "acento_escuro": 178,
     "acento_profundo": 94, "secao": 226, "brilho": 231},
    {"nome": "Lavanda", "desc": "violeta suave", "acento": 147, "acento_escuro": 104,
     "acento_profundo": 60, "secao": 183, "brilho": 231},
)
_TEMA_ATUAL = [0]
INTENSIDADES = ("leve", "normal", "turbo")
INTERVALOS_RISADA = (12.0, 20.0, 30.0, 0.0)
INTERVALOS_CICLO = (12.0, 20.0, 30.0)

# Efeitos de fundo (desenhados só nos espaços vazios da tela)
FUNDOS = (
    ("brasas", "Brasas", "faíscas subindo devagar"),
    ("matrix", "Matrix", "chuva de código caindo"),
    ("estrelas", "Estrelas", "céu pontilhado piscando"),
    ("nenhum", "Nenhum", "fundo limpo, sem efeito"),
)
NOMES_FUNDOS = tuple(f[0] for f in FUNDOS)

# Estilos de moldura das janelas (o título continua com o gradiente do tema)
MOLDURAS = (
    {"nome": "cmd", "desc": "clássica preta e vermelha", "ve": "║", "vd": "║", "h": "═",
     "cse": "", "csd": "", "cie": "╚", "cid": "╝", "prefixo": "▐ "},
    {"nome": "Redonda", "desc": "cantos arredondados", "ve": "│", "vd": "│", "h": "─",
     "cse": "╭", "csd": "╮", "cie": "╰", "cid": "╯", "prefixo": "▐ "},
    {"nome": "Bloco", "desc": "traço grosso de terminal raiz", "ve": "┃", "vd": "┃", "h": "━",
     "cse": "┏", "csd": "┓", "cie": "┗", "cid": "┛", "prefixo": "▌ "},
    {"nome": "Dupla", "desc": "moldura dupla de luxo", "ve": "║", "vd": "║", "h": "═",
     "cse": "╔", "csd": "╗", "cie": "╚", "cid": "╝", "prefixo": "▐ "},
)


def _tema():
    return TEMAS_UI[_TEMA_ATUAL[0] % len(TEMAS_UI)]


def _nome_fundo(chave):
    for k, nome, _desc in FUNDOS:
        if k == chave:
            return nome
    return "Nenhum"


def _bool_pref(valor, padrao=True):
    if valor is None:
        return padrao
    if isinstance(valor, bool):
        return valor
    if isinstance(valor, (int, float)):
        return bool(valor)
    if isinstance(valor, str):
        return valor.strip().lower() not in ("", "0", "nao", "não", "false", "off")
    return bool(valor)


def _caminho_prefs_ui():
    return BASE_DIR / "backup_celular" / "ui_preferencias.json"


def _carregar_prefs_ui():
    if os.environ.get("CELULAR_USB_SEM_PREFS"):
        return {}
    try:
        dados = json.loads(_caminho_prefs_ui().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dados if isinstance(dados, dict) else {}


def _salvar_prefs_ui(dados):
    if os.environ.get("CELULAR_USB_SEM_PREFS"):
        return
    try:
        caminho = _caminho_prefs_ui()
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def _prefs_ui_efetivas():
    # Lê o JSON de preferências e devolve tudo validado com os padrões.
    dados = _carregar_prefs_ui()
    p = {}
    try:
        p["tema"] = int(dados.get("tema", 0)) % len(TEMAS_UI)
    except (TypeError, ValueError):
        p["tema"] = 0
    intens = dados.get("intensidade")
    p["intensidade"] = intens if intens in INTENSIDADES else "leve"
    fundo = dados.get("fundo")
    if fundo not in NOMES_FUNDOS:
        fundo = "brasas" if _bool_pref(dados.get("particulas"), True) else "nenhum"
    p["fundo"] = fundo
    try:
        p["moldura"] = int(dados.get("moldura", 0)) % len(MOLDURAS)
    except (TypeError, ValueError):
        p["moldura"] = 0
    p["scanlines"] = _bool_pref(dados.get("scanlines"), False)
    p["hud"] = _bool_pref(dados.get("hud"), True)
    p["aura"] = _bool_pref(dados.get("aura"), True)
    p["glitch"] = _bool_pref(dados.get("glitch"), True)
    p["som"] = _bool_pref(dados.get("som"), True)
    try:
        intervalo = float(dados.get("intervalo_risada", INTERVALO_RISADA))
    except (TypeError, ValueError):
        intervalo = INTERVALO_RISADA
    if intervalo <= 0:
        p["intervalo_risada"] = INTERVALO_RISADA
        p["risada_auto"] = False
    else:
        if intervalo not in INTERVALOS_RISADA:
            intervalo = INTERVALO_RISADA
        p["intervalo_risada"] = intervalo
        p["risada_auto"] = _bool_pref(dados.get("risada_auto"), True)
    return p


_BITS_BRAILLE = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))
_BRAILLE_CH = tuple(chr(0x2800 + i) for i in range(256))


class _Braille:
    # Tela de pontos em braille: cada caractere é uma célula de 2x4 pontos.

    def __init__(self, cols: int, linhas: int):
        self.cols = cols
        self.linhas = linhas
        self.px = cols * 2
        self.py = linhas * 4
        self.mask = [[0] * cols for _ in range(linhas)]
        self.brilho = [[0.0] * cols for _ in range(linhas)]
        self.fam = [[-1] * cols for _ in range(linhas)]

    def ponto(self, x: int, y: int, brilho: float = 1.0, fam: int = 0) -> None:
        if 0 <= x < self.px and 0 <= y < self.py:
            c, l = x >> 1, y >> 2
            self.mask[l][c] |= _BITS_BRAILLE[y & 3][x & 1]
            if brilho >= self.brilho[l][c]:
                self.brilho[l][c] = brilho
                self.fam[l][c] = fam

    def para_celulas(self, paletas: dict):
        grade = []
        for l in range(self.linhas):
            linha = []
            for c in range(self.cols):
                m = self.mask[l][c]
                if not m:
                    linha.append(_CELULA_VAZIA)
                    continue
                pal = paletas.get(self.fam[l][c]) or paletas[FAM_OSSO]
                b = max(0.0, min(1.0, self.brilho[l][c]))
                idx = int(round(b * (len(pal) - 1)))
                linha.append((_BRAILLE_CH[m], pal[idx]))
            grade.append(linha)
        return grade


_CELULA_VAZIA = (" ", None)


def _compactar(cv, paletas: dict) -> bytes:
    # Quadro braille compacto: 2 bytes por célula (máscara de pontos, cor).
    # Máscara 0 = célula vazia; cor 0 nunca é usada nas paletas.
    cols, linhas = cv.cols, cv.linhas
    dados = bytearray(cols * linhas * 2)
    i = 0
    for l in range(linhas):
        mrow = cv.mask[l]
        brow = cv.brilho[l]
        frow = cv.fam[l]
        for c in range(cols):
            m = mrow[c]
            if m:
                pal = paletas.get(frow[c]) or paletas[FAM_OSSO]
                b = brow[c]
                if b <= 0.0:
                    idx = 0
                elif b >= 1.0:
                    idx = len(pal) - 1
                else:
                    idx = int(round(b * (len(pal) - 1)))
                dados[i] = m
                dados[i + 1] = pal[idx]
            i += 2
    return bytes(dados)


def _colar_frame(grade, topo, col_ini, frame, cols, linhas, larg_max, alt_max):
    # Cola um quadro compacto na grade (recortando pelo espaço disponível).
    n_linhas = min(linhas, max(0, alt_max), max(0, len(grade) - topo))
    n_cols = min(cols, max(0, larg_max))
    for l in range(n_linhas):
        alvo = grade[topo + l]
        base = l * cols * 2
        for c in range(n_cols):
            m = frame[base + c * 2]
            if m:
                alvo[col_ini + c] = (_BRAILLE_CH[m], frame[base + c * 2 + 1])


# ------------------------------- modelo 3D ---------------------------------

# Caveiras em nuvem de pontos: superfícies em grade com jitter (uniformes, sem
# listras), tubos para mandíbula/maçãs/bordas, dentes elipsoidais com vãos e
# chifres em tubo curvo. Tudo determinístico (mesmo desenho a cada execução).

TAU = math.tau


def _norm3(x, y, z):
    d = math.sqrt(x * x + y * y + z * z) or 1.0
    return x / d, y / d, z / d


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def grade_elipsoide(centro, raios, nt, nv, familia, filtro=None, deform=None, seed=0, jitter=0.8):
    # Grade lat-long com jitter determinístico: pontos uniformes e sem listras.
    cx, cy, cz = centro
    rx, ry, rz = raios
    rng = random.Random(seed * 7919 + 17)
    pts = []
    for i in range(nt):
        for j in range(nv):
            v = math.pi * (i + 0.5 + rng.uniform(-0.38, 0.38) * jitter) / nt
            a = TAU * (j + 0.5 + (0.5 if i & 1 else 0.0) + rng.uniform(-0.32, 0.32) * jitter) / nv
            sv, cvy = math.sin(v), math.cos(v)
            sa, ca = math.sin(a), math.cos(a)
            ux, uy, uz = sv * sa, cvy, sv * ca
            x, y, z = cx + rx * ux, cy + ry * uy, cz + rz * uz
            nx, ny, nz = _norm3(ux / rx, uy / ry, uz / rz)
            if deform is not None:
                desl = deform(a, v, x, y, z)
                if desl:
                    x += nx * desl
                    y += ny * desl
                    z += nz * desl
            if filtro is not None and not filtro(x, y, z, a):
                continue
            pts.append((x, y, z, nx, ny, nz, familia))
    return pts


def tubo(path_fn, raio_fn, nt, ntheta, familia, ref=(0.0, 0.0, 1.0), filtro=None):
    # Tubo ao longo de uma curva 3D com raio variável.
    pts = []
    for i in range(nt):
        t = i / (nt - 1)
        p = path_fn(t)
        eps = 1e-3
        p1 = path_fn(min(1.0, t + eps))
        p0 = path_fn(max(0.0, t - eps))
        tang = _norm3(p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
        n1 = _cross(tang, ref)
        if n1[0] * n1[0] + n1[1] * n1[1] + n1[2] * n1[2] < 1e-6:
            n1 = _cross(tang, (1.0, 0.0, 0.0))
        n1 = _norm3(*n1)
        n2 = _norm3(*_cross(tang, n1))
        r = raio_fn(t)
        for j in range(ntheta):
            th = TAU * (j + 0.5) / ntheta
            c, s = math.cos(th), math.sin(th)
            dx = c * n1[0] + s * n2[0]
            dy = c * n1[1] + s * n2[1]
            dz = c * n1[2] + s * n2[2]
            x, y, z = p[0] + r * dx, p[1] + r * dy, p[2] + r * dz
            if filtro is not None and not filtro(x, y, z):
                continue
            pts.append((x, y, z, dx, dy, dz, familia))
    return pts


def dente(x, y, z, ang, rx, ry, rz, familia, nlat=5, nlon=8):
    # Dente elipsoidal alinhado ao arco (ang = ângulo no arco).
    tx, tz = math.cos(ang), -math.sin(ang)
    rdx, rdz = math.sin(ang), math.cos(ang)
    pts = []
    for i in range(nlat):
        v = math.pi * (i + 0.5) / nlat
        sv, cv_ = math.sin(v), math.cos(v)
        for j in range(nlon):
            u = TAU * (j + 0.5) / nlon
            lt = rx * sv * math.cos(u)
            ly = ry * cv_
            lz = rz * sv * math.sin(u)
            px = x + tx * lt + rdx * lz
            py = y + ly
            pz = z + tz * lt + rdz * lz
            nx = tx * lt / rx + rdx * lz / rz
            ny = ly / ry
            nz = tz * lt / rx + rdz * lz / rz
            nx, ny, nz = _norm3(nx, ny, nz)
            pts.append((px, py, pz, nx, ny, nz, familia))
    return pts


# ----------------------------- furos / formato -----------------------------

def _buraco_olho(x, y, z):
    if z < 0.10:
        return False
    for sx in (-1, 1):
        if ((x - sx * 0.235) / 0.195) ** 2 + ((y - 0.055) / 0.158) ** 2 < 1.0:
            return True
    return False


def _buraco_olho_capuz(x, y, z):
    if z < 0.08:
        return False
    for sx in (-1, 1):
        if ((x - sx * 0.245) / 0.25) ** 2 + ((y - 0.06) / 0.20) ** 2 < 1.0:
            return True
        if abs(x - sx * 0.25) < 0.23 and abs(y - 0.075) < 0.17:
            return True
    return False


def _buraco_nariz(x, y, z):
    if z < 0.15:
        return False
    if (x / 0.050) ** 2 + ((y + 0.120) / 0.070) ** 2 < 1.0:
        return True
    if (x / 0.090) ** 2 + ((y + 0.230) / 0.072) ** 2 < 1.0:
        return True
    return False


def _deform_cranio(a, v, x, y, z):
    frente = max(0.0, math.cos(a))
    lado = abs(math.sin(a))
    # arco da sobrancelha pra fora
    d = 0.055 * math.exp(-((y - 0.225) / 0.055) ** 2) * (frente ** 4)
    # têmporas levemente afundadas
    d -= 0.030 * math.exp(-((y - 0.04) / 0.13) ** 2) * (lado ** 4)
    # testa um pouco mais reta
    d += 0.020 * math.exp(-((y - 0.42) / 0.14) ** 2) * (frente ** 4)
    return d


def _z_rosto(x, y):
    return 0.555 - 0.52 * x * x - 0.20 * (y - 0.02) ** 2


def _aro_orbita(sx, familia, olhos_grandes=False):
    # Borda da órbita (osso em volta do olho vazio) — dá o contorno da caveira.
    if olhos_grandes:
        cx, cy, rx, ry = sx * 0.245, 0.06, 0.26, 0.205
    else:
        cx, cy, rx, ry = sx * 0.235, 0.055, 0.205, 0.168
    pts = []
    n = 64
    for anel, (fr, dz, brilho_n) in enumerate(((0.86, 0.010, 1.0), (1.0, 0.030, 1.0), (1.15, 0.010, 1.0))):
        for i in range(n):
            th = TAU * (i + 0.5) / n
            x = cx + fr * rx * math.cos(th)
            y = cy + fr * ry * math.sin(th)
            z = _z_rosto(x, y) + dz
            # normal aproximada: mistura da radial com +z
            rx0, ry0 = fr * math.cos(th), fr * math.sin(th)
            nx, ny, nz = _norm3(rx0 * 1.2, ry0 * 1.2, 0.9)
            pts.append((x, y, z, nx, ny, nz, familia))
    return pts


def _zigomatico(sx, familia):
    def path(t):
        # do canto externo do olho até perto da orelha
        x = sx * (0.355 + 0.27 * math.sin(math.pi * t * 0.72) - 0.03 * t)
        y = -0.045 - 0.075 * math.sin(math.pi * t * 0.85) - 0.02 * t
        z = 0.475 - 0.66 * t + 0.06 * math.sin(math.pi * t)
        return (x, y, z)

    return tubo(path, lambda t: 0.062 * (1.0 - 0.35 * t), 26, 12, familia, ref=(0.0, 1.0, 0.0))


def _dentes_arcada(y, rx, z0, rz, a_max, n, alt, fam, larg=0.022):
    pts = []
    passo = 2 * a_max / n
    for i in range(n):
        a = -a_max + (i + 0.5) * passo
        x = rx * math.sin(a)
        z = z0 + rz * math.cos(a)
        # dentes da frente maiores, com vão entre um e outro
        frente = 0.78 + 0.30 * math.cos(a)
        pts += dente(x, y, z, a, larg * frente, alt, 0.026 * frente, fam, 5, 8)
    return pts


def _partes_osso(olhos_grandes=False, familia=FAM_OSSO):
    olhos = _buraco_olho_capuz if olhos_grandes else _buraco_olho
    pts = []

    def filtro_cranio(x, y, z, a):
        return not (olhos(x, y, z) or _buraco_nariz(x, y, z))

    # 1) caixa craniana
    pts += grade_elipsoide((0.0, 0.26, -0.045), (0.605, 0.615, 0.665), 40, 72, familia,
                           filtro_cranio, deform=_deform_cranio, seed=1)

    # 2) maxila (meio do rosto)
    def filtro_maxila(x, y, z, a):
        if y < -0.40 and z > -0.02:      # espaço da boca / dentes
            return False
        if olhos(x, y, z) or _buraco_nariz(x, y, z):
            return False
        return True

    pts += grade_elipsoide((0.0, -0.14, 0.20), (0.45, 0.29, 0.41), 28, 56, familia, filtro_maxila, seed=2)

    # 3) zigomáticos (maçãs do rosto)
    for sx in (-1, 1):
        pts += _zigomatico(sx, familia)

    # 4) bordas das órbitas
    for sx in (-1, 1):
        pts += _aro_orbita(sx, familia, olhos_grandes)

    # 5) arcada superior + gengiva
    pts += _dentes_arcada(-0.398, 0.300, 0.125, 0.415, 1.18, 11, 0.062, familia)

    def path_gengiva(t):
        a = -1.26 + 2.52 * t
        return (0.300 * math.sin(a), -0.325, 0.125 + 0.415 * math.cos(a))

    pts += tubo(path_gengiva, lambda t: 0.036, 40, 10, familia, ref=(0.0, 1.0, 0.0))

    # 6) arcada inferior
    pts += _dentes_arcada(-0.575, 0.270, 0.115, 0.405, 1.12, 11, 0.054, familia, larg=0.020)

    # 7) mandíbula (corpo em U)
    def path_mandibula(t):
        a = -1.58 + 3.16 * t
        y = -0.665 - 0.035 * math.cos(a) ** 2
        return (0.302 * math.sin(a), y, 0.105 + 0.415 * math.cos(a))

    pts += tubo(path_mandibula, lambda t: 0.062 + 0.014 * math.cos(math.pi * (t - 0.5)) ** 2,
                52, 12, familia, ref=(0.0, 1.0, 0.0))

    # queixo
    pts += grade_elipsoide((0.0, -0.705, 0.515), (0.165, 0.075, 0.060), 9, 16, familia, seed=3)

    # ramos da mandíbula (laterais subindo até a orelha)
    for sx in (-1, 1):
        def path_ramo(t, sx=sx):
            return (sx * (0.300 + 0.085 * t), -0.655 + 0.46 * t, 0.085 - 0.075 * t)

        pts += tubo(path_ramo, lambda t: 0.062 - 0.018 * t, 20, 10, familia, ref=(0.0, 0.0, 1.0))
    return pts


def _chifres():
    # Dois chifres curvos saindo do topo lateral do crânio.
    pts = []
    for sx in (-1, 1):
        def curva(t, sx=sx):
            x = sx * (0.330 + 0.540 * math.sin(1.55 * t) - 0.200 * t * t)
            y = 0.470 + 0.760 * (t ** 1.18)
            z = 0.050 + 0.100 * t - 0.060 * t * t
            return (x, y, z)

        def raio(t):
            base = 0.148 * (1.0 - t) ** 0.84 + 0.008
            return base * (1.0 + 0.028 * math.sin(t * 22.0))

        nt, ntheta = 40, 22
        for i in range(nt):
            t = i / (nt - 1)
            p = curva(t)
            eps = 1e-3
            p1 = curva(min(1.0, t + eps))
            p0 = curva(max(0.0, t - eps))
            tang = _norm3(p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
            n1 = _norm3(*_cross(tang, (0.0, 0.0, 1.0)))
            n2 = _norm3(*_cross(tang, n1))
            r = raio(t)
            for j in range(ntheta):
                th = TAU * (j + 0.5) / ntheta + i * 0.10
                c, s = math.cos(th), math.sin(th)
                dx = c * n1[0] + s * n2[0]
                dy = c * n1[1] + s * n2[1]
                dz = c * n1[2] + s * n2[2]
                pts.append((p[0] + r * dx, p[1] + r * dy, p[2] + r * dz, dx, dy, dz, FAM_CHIFRE))
    return pts


def _chifres_capuz():
    # Chifres que saem do alto do capuz e crescem pra fora, acima do capuz.
    pts = []
    for sx in (-1, 1):
        def curva(t):
            ang = 1.42 * t
            x = sx * (0.43 + 0.52 * math.sin(ang) + 0.07 * t)
            y = 0.58 + 1.00 * (t ** 1.25)
            z = 0.10 + 0.10 * t - 0.05 * t * t
            return (x, y, z)

        def raio(t):
            return (0.132 * (1.0 - t) ** 0.82 + 0.008) * (1.0 + 0.028 * math.sin(t * 22.0))

        nt, ntheta = 38, 22
        for i in range(nt):
            t = i / (nt - 1)
            p = curva(t)
            eps = 1e-3
            p1 = curva(min(1.0, t + eps))
            p0 = curva(max(0.0, t - eps))
            tang = _norm3(p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
            n1 = _norm3(*_cross(tang, (0.0, 0.0, 1.0)))
            n2 = _norm3(*_cross(tang, n1))
            r = raio(t)
            for j in range(ntheta):
                th = TAU * (j + 0.5) / ntheta + i * 0.10
                c, s = math.cos(th), math.sin(th)
                dx = c * n1[0] + s * n2[0]
                dy = c * n1[1] + s * n2[1]
                dz = c * n1[2] + s * n2[2]
                pts.append((p[0] + r * dx, p[1] + r * dy, p[2] + r * dz, dx, dy, dz, FAM_CHIFRE))
    return pts


def _capuz():
    # Capuz em volta da caveira, com abertura frontal e borda destacada.
    pts = []
    hcx, hcy, hcz = 0.0, 0.24, -0.14
    hrx, hry, hrz = 0.90, 1.07, 0.90

    def filtro(x, y, z, a):
        if z > -0.04 and (x / 0.60) ** 2 + ((y + 0.12) / 0.68) ** 2 < 1.0:
            return False
        return True

    def deform(a, v, x, y, z):
        # dobras suaves de tecido
        return 0.012 * math.sin(5.0 * a + 2.0 * v) * math.sin(v * 0.9)

    pts += grade_elipsoide((hcx, hcy, hcz), (hrx, hry, hrz), 38, 60, FAM_CAPUZ, filtro, deform=deform, seed=4)

    # borda do capuz em volta da abertura
    cx, cy, rx, ry = 0.0, -0.12, 0.60, 0.68
    n = 72
    for fr, dz in ((0.955, 0.012), (1.0, 0.040), (1.05, 0.012)):
        for i in range(n):
            th = TAU * (i + 0.5) / n
            x = cx + fr * rx * math.cos(th)
            y = cy + fr * ry * math.sin(th)
            q = 1.0 - (x / hrx) ** 2 - ((y - hcy) / hry) ** 2
            if q <= 0.02:
                continue
            z = hcz + hrz * math.sqrt(q) + dz
            nx, ny, nz = _norm3(math.cos(th) * 1.4, math.sin(th) * 1.4, 0.8)
            pts.append((x, y, z, nx, ny, nz, FAM_CAPUZ))
    return pts


_CACHE = {}


def obter_modelo(nome):
    if nome in _CACHE:
        return _CACHE[nome]
    if nome == "normal":
        pts = _partes_osso(False, FAM_OSSO)
    elif nome == "chifres":
        pts = _partes_osso(False, FAM_OSSO) + _chifres()
    elif nome == "capuz":
        pts = _partes_osso(True, FAM_CAVEIRA) + _capuz()
    elif nome == "capuz_chifres":
        pts = _partes_osso(True, FAM_CAVEIRA) + _capuz() + _chifres_capuz()
    else:
        raise KeyError(nome)
    info = {
        "r_max": max(math.hypot(p[0], p[2]) for p in pts),
        "y_min": min(p[1] for p in pts),
        "y_max": max(p[1] for p in pts),
        "n": len(pts),
    }
    _CACHE[nome] = (pts, info)
    return _CACHE[nome]


# ------------------------------ projeção 3D --------------------------------

_LUZ = _norm3(-0.38, 0.50, 0.80)

# Modelos com a inclinação (tilt) já aplicada nos pontos e nas normais.
# Guarda o resultado por (nome, tilt) pra não recalcular a cada quadro.
_MODELOS_TILT = {}


def obter_modelo_tilt(nome, tilt):
    # Devolve (pontos, info) com o modelo já inclinado pra frente.
    chave = (nome, round(tilt, 4))
    if chave in _MODELOS_TILT:
        return _MODELOS_TILT[chave]
    pontos, _info = obter_modelo(nome)
    ct, st = math.cos(tilt), math.sin(tilt)
    saida = []
    for (x, y, z, nx, ny, nz, fam) in pontos:
        saida.append((x, y * ct - z * st, y * st + z * ct,
                      nx, ny * ct - nz * st, ny * st + nz * ct, fam))
    info = {
        "r_max": max(math.hypot(p[0], p[2]) for p in saida),
        "y_min": min(p[1] for p in saida),
        "y_max": max(p[1] for p in saida),
        "n": len(saida),
    }
    modelo_t = (saida, info)
    _MODELOS_TILT[chave] = modelo_t
    return modelo_t


def _ajuste_modelo(info, px_w, px_h):
    # Escala e centro pra caber o modelo na área de pixels (2x4 por célula).
    s = min((px_w * 0.96) / (2.0 * info["r_max"]), (px_h * 0.96) / (info["y_max"] - info["y_min"]))
    cx = px_w / 2.0
    yc = (info["y_min"] + info["y_max"]) / 2.0
    cy = px_h / 2.0 + yc * s
    return s, cx, cy


def desenhar_pontos(pontos, cols, linhas, info, angulo=0.0, culling=True):
    # Projeta os pontos 3D (já inclinados) em braille, girando em torno do eixo Y.
    # Laço "inline" (sem chamada por ponto) pra segurar 24-30 FPS no giro.
    # A área de desenho ganha 1 linha/coluna de folga em volta, então não
    # precisa checar limites dentro do laço (o ajuste garante que tudo cabe).
    mask = [[0] * (cols + 2) for _ in range(linhas + 2)]
    brilho = [[0.0] * (cols + 2) for _ in range(linhas + 2)]
    fams = [[-1] * (cols + 2) for _ in range(linhas + 2)]
    s, cx, cy = _ajuste_modelo(info, cols * 2, linhas * 4)
    ca, sa = math.cos(angulo), math.sin(angulo)
    lx, ly, lz = _LUZ
    lxr = lx * ca - lz * sa
    lzr = lx * sa + lz * ca
    ox = cx + 4.0
    oy = cy + 4.0
    bits = _BITS_BRAILLE
    for (x, y, z, nx, ny, nz, fam) in pontos:
        zr = -x * sa + z * ca
        if culling and zr < -0.06:
            continue
        luz = nx * lxr + ny * ly + nz * lzr
        if luz <= 0.0:
            b = 0.22
        elif luz > 0.9259259259:
            b = 1.0
        else:
            b = 0.22 + 0.8424 * luz
        px = int(ox + s * (x * ca + z * sa) + 0.5)
        py = int(oy - s * y + 0.5)
        c = px >> 1
        l = py >> 2
        mask[l][c] |= bits[(py & 3)][px & 1]
        if b >= brilho[l][c]:
            brilho[l][c] = b
            fams[l][c] = fam
    cv = _Braille(cols, linhas)
    for l in range(linhas):
        cv.mask[l] = mask[l + 1][1:cols + 1]
        cv.brilho[l] = brilho[l + 1][1:cols + 1]
        cv.fam[l] = fams[l + 1][1:cols + 1]
    return cv, (s, cx, cy)


# --------------------------- terminal / células ----------------------------

def _tamanho_terminal():
    try:
        ts = os.get_terminal_size()
        return ts.columns, ts.lines
    except OSError:
        return 100, 32


# Fundo reservado (-1) para os espaços que fazem parte de um texto colado:
# efeitos de fundo (brasas, matrix, estrelas, aura) não invadem esses espaços.
_BG_RESERVADO = -1


def _colar(grade, linha, col, texto, fg, bg=None):
    if not (0 <= linha < len(grade)):
        return
    alvo = grade[linha]
    n = len(alvo)
    if col < 0:
        texto = texto[-col:]
        col = 0
    for i, ch in enumerate(texto):
        c = col + i
        if c >= n:
            break
        if ch == " ":
            alvo[c] = (" ", None, bg if bg is not None else _BG_RESERVADO)
        else:
            alvo[c] = (ch, fg, bg)


def _colar_centro(grade, linha, col_ini, largura, texto, fg):
    if len(texto) > largura:
        texto = texto[:largura]
    _colar(grade, linha, col_ini + max(0, (largura - len(texto)) // 2), texto, fg)


def _linha_ansi(celulas):
    partes = ["\x1b[48;5;16m"]
    atual_fg = None
    atual_bg = None
    for cel in celulas:
        if len(cel) == 3:
            ch, fg, bg = cel
        else:
            ch, fg = cel
            bg = None
        if ch == " ":
            fg = None
        if bg is None or bg < 0:
            if atual_bg != 16:
                partes.append("\x1b[48;5;16m")
                atual_bg = 16
        elif bg != atual_bg:
            partes.append(f"\x1b[48;5;{bg}m")
            atual_bg = bg
        if fg != atual_fg:
            partes.append("\x1b[39m" if fg is None else f"\x1b[38;5;{fg}m")
            atual_fg = fg
        partes.append(ch)
    partes.append("\x1b[0m")
    return "".join(partes)


def _ativar_vt_windows() -> bool:
    # Liga o processamento de sequências ANSI no console do Windows 10/11.
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        modo = wintypes.DWORD()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(modo)):
            return False
        if modo.value & 0x0004:
            return True
        return bool(kernel32.SetConsoleMode(handle, modo.value | 0x0004))
    except Exception:
        return False


class _TerminalRaw:
    # Tela alternativa + modo cru do teclado; restaura tudo ao sair.

    def __enter__(self):
        self._fd = None
        if os.name != "nt":
            import termios
            import tty
            try:
                self._fd = sys.stdin.fileno()
                self._termios = termios.tcgetattr(self._fd)
                tty.setcbreak(self._fd)
                # Ctrl+C vira o byte 0x03 (tratado como "sair" na TUI) em vez
                # de derrubar o programa com KeyboardInterrupt.
                attrs = termios.tcgetattr(self._fd)
                attrs[3] &= ~termios.ISIG
                termios.tcsetattr(self._fd, termios.TCSANOW, attrs)
                try:
                    termios.tcflush(self._fd, termios.TCIFLUSH)
                except termios.error:
                    pass
            except (OSError, ValueError, termios.error):
                self._fd = None
        else:
            if not _ativar_vt_windows():
                raise RuntimeError("este console não suporta a interface colorida")
            try:
                import msvcrt
                while msvcrt.kbhit():
                    msvcrt.getwch()
            except Exception:
                pass
        self._saida = sys.stdout
        self._saida.write("\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[2J\x1b[H")
        self._saida.flush()
        return self

    def __exit__(self, *exc):
        try:
            self._saida.write("\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l")
            self._saida.flush()
        finally:
            if self._fd is not None:
                import termios
                termios.tcsetattr(self._fd, termios.TCSADRAIN, self._termios)
        return False


CODIGO_OLHO = [
    "rot++;", "if(x){", "0x360;", "hack();", "spin();", "dot3D()", "usb();", "eyes++;",
    "for(;;)", "x^=y;", "await p", "exec();", "code();", "draw();", "}else{", "skull()",
    "usb(0);", "while(", "render", "return",
]
CODIGO_INTERVALO = 0.55
TILT_CAVEIRA = -0.05
TILT_CAPUZ = -0.05
N_QUADROS_GIRO = 24
DURACAO_GIRO = 0.85
FPS_GIRO = 30.0
_MAPA_SETAS = {"A": "cima", "B": "baixo", "C": "direita", "D": "esquerda",
               "Z": "shift_tab", "H": "home", "F": "end"}
_MAPA_ESPECIAIS = {"1": "home", "7": "home", "4": "end", "8": "end",
                   "3": "delete", "5": "pgup", "6": "pgdown"}

# Abas da interface: (rótulo, modelo, tem menu?, descrição do rodapé)
ABAS = (
    ("CAVEIRA", "normal", True, "caveira normal · pontinhos em 3D"),
    ("CHIFRES", "chifres", True, "caveira com chifres · pontinhos em 3D"),
    ("CAPUZ", "capuz", False, "caveira preta · capuz · linhas de código nos olhos"),
    ("CAPUZ+", "capuz_chifres", False, "caveira preta · capuz com chifres · código nos olhos"),
)

_PALETAS_OSSO = {FAM_OSSO: PALETA_OSSO, FAM_CHIFRE: PALETA_CHIFRE}
_PALETAS_CAPUZ = {
    FAM_CAPUZ: PALETA_CAPUZ,
    FAM_CAVEIRA: PALETA_CAVEIRA,
    FAM_OSSO: PALETA_OSSO,
    FAM_CHIFRE: PALETA_CHIFRE,
}

CODIGO_RISADA_INTERVALO = 0.09
PALETA_CODIGO_RISADA = [160, 196, 203, 210, 217, 224, 231]


# ---------------------------------------------------------------------------
# Animações da caveira: risada a cada 12s (com áudio) + animações de ócio
# ---------------------------------------------------------------------------

INTERVALO_RISADA = 12.0
FPS_RISADA = 15.0
FPS_OCIO = 12.0
MANDIBULA_MAX = 0.21


def _aplicar_pose(pontos, yaw=0.0, pitch=0.0, roll=0.0, mandibula=0.0):
    # Gira o modelo (yaw em Y, pitch em X, roll em Z) e abre a mandíbula
    # (pontos abaixo da boca, só das famílias de osso/caveira) pra caveira rir.
    cr, sr = math.cos(roll), math.sin(roll)
    cp, sp = math.cos(pitch), math.sin(pitch)
    ca, sa = math.cos(yaw), math.sin(yaw)
    cranio = (FAM_OSSO, FAM_CAVEIRA)
    saida = []
    add = saida.append
    for (x, y, z, nx, ny, nz, fam) in pontos:
        if mandibula and fam in cranio and y < -0.40:
            f = (-0.40 - y) / 0.13
            if f > 1.0:
                f = 1.0
            m = mandibula * f
            y -= m
            z -= 0.10 * m
        # roll (em x-y)
        if roll:
            x, y = x * cr - y * sr, x * sr + y * cr
            nx, ny = nx * cr - ny * sr, nx * sr + ny * cr
        # pitch (em y-z)
        if pitch:
            y, z = y * cp - z * sp, y * sp + z * cp
            ny, nz = ny * cp - nz * sp, ny * sp + nz * cp
        # yaw (em x-z)
        if yaw:
            x, z = x * ca + z * sa, -x * sa + z * ca
            nx, nz = nx * ca + nz * sa, -nx * sa + nz * ca
        add((x, y, z, nx, ny, nz, fam))
    return saida


def _risada_classica(t, dur=2.0):
    env = min(1.0, t / 0.12) * min(1.0, max(0.0, dur - t) / 0.28)
    f = 4.5
    chomp = abs(math.sin(math.pi * f * t)) ** 0.8
    yaw = 0.10 * env * math.sin(TAU * 2.25 * t)
    pitch = -0.05 * env * math.sin(TAU * 4.5 * t)
    roll = 0.10 * env * math.sin(TAU * 2.25 * t)
    return yaw, pitch, roll, MANDIBULA_MAX * env * chomp


def _risada_gargalhada(t, dur=2.4):
    env = min(1.0, t / 0.15) * min(1.0, max(0.0, dur - t) / 0.32)
    f = 4.0
    chomp = abs(math.sin(math.pi * f * t)) ** 0.7
    yaw = 0.15 * env * math.sin(TAU * 1.6 * t)
    pitch = env * (-0.15 + 0.05 * math.sin(TAU * 4.0 * t))
    roll = 0.15 * env * math.sin(TAU * 2.0 * t)
    return yaw, pitch, roll, MANDIBULA_MAX * env * (0.12 + 0.88 * chomp)


def _risada_malvada(t, dur=2.2):
    env = min(1.0, t / 0.12) * min(1.0, max(0.0, dur - t) / 0.26)
    f = 5.0
    mistura = min(1.0, max(0.0, (t - 0.30) / 0.22))
    chomp = (1.0 - mistura) * min(1.0, t / 0.30) + mistura * abs(math.sin(math.pi * f * t)) ** 0.75
    yaw = 0.20 * env * math.sin(TAU * 0.9 * t + 0.6)
    pitch = 0.09 * env * math.cos(TAU * 1.5 * t)
    roll = 0.14 * env * math.sin(TAU * 2.5 * t) * (0.4 + 0.6 * mistura)
    return yaw, pitch, roll, MANDIBULA_MAX * env * chomp


def _ocio_olhar(t, dur=3.0):
    u = (t / dur) % 1.0
    yaw = 0.36 * math.sin(TAU * u)
    pitch = 0.03 * math.sin(TAU * 2 * u)
    roll = 0.045 * math.sin(TAU * u + 0.8)
    return yaw, pitch, roll, 0.0


def _ocio_curioso(t, dur=2.5):
    u = (t / dur) % 1.0
    yaw = 0.15 * math.sin(TAU * 2 * u)
    pitch = 0.045 * math.sin(TAU * 2 * u + 1.0)
    roll = 0.20 * math.sin(TAU * u)
    return yaw, pitch, roll, 0.0


def _ocio_observar(t, dur=2.0):
    u = (t / dur) % 1.0
    yaw = 0.32 * math.sin(TAU * u)
    pitch = 0.08 * math.sin(TAU * u + 1.2)
    roll = 0.06 * math.sin(TAU * 2 * u)
    mand = 0.035 * (0.5 + 0.5 * math.sin(TAU * 3 * u))
    return yaw, pitch, roll, mand


def _risada_psico(t, dur=2.4):
    # risada de psicopata: cabeça tremendo rápido e queixo num ritmo alucinado
    env = min(1.0, t / 0.10) * min(1.0, max(0.0, dur - t) / 0.24)
    f = 6.0
    chomp = abs(math.sin(math.pi * f * t)) ** 0.62
    yaw = 0.20 * env * math.sin(TAU * 2.9 * t)
    pitch = 0.09 * env * math.sin(TAU * 5.8 * t + 0.4)
    roll = 0.20 * env * math.sin(TAU * 2.3 * t + 1.1)
    return yaw, pitch, roll, MANDIBULA_MAX * env * (0.06 + 0.94 * chomp)


def _ocio_dancar(t, dur=2.0):
    # dança: gingado lateral no compasso com a mandíbula batendo
    u = (t / dur) % 1.0
    yaw = 0.19 * math.sin(TAU * 2 * u)
    pitch = 0.055 * math.sin(TAU * 2 * u + 0.8)
    roll = 0.19 * math.sin(TAU * u)
    mand = 0.04 + 0.11 * abs(math.sin(math.pi * 4 * u)) ** 0.8
    return yaw, pitch, roll, mand


def _ocio_sono(t, dur=2.6):
    # sono: a cabeça vai tombando devagar e volta, queixo caído
    u = (t / dur) % 1.0
    yaw = 0.05 * math.sin(TAU * u)
    pitch = 0.14 * (0.5 - 0.5 * math.cos(TAU * u))
    roll = 0.12 * math.sin(TAU * u + 2.0) * (0.5 + 0.5 * math.sin(TAU * u))
    mand = 0.03 + 0.035 * (0.5 + 0.5 * math.sin(TAU * 2 * u))
    return yaw, pitch, roll, mand


# nome -> (duração em segundos, fps, repete?, função que devolve yaw/pitch/roll/mandíbula)
_ANIMS = {
    "risada": (2.0, FPS_RISADA, False, _risada_classica),
    "gargalhada": (2.4, FPS_RISADA, False, _risada_gargalhada),
    "risada_malvada": (2.2, FPS_RISADA, False, _risada_malvada),
    "risada_psico": (2.4, FPS_RISADA, False, _risada_psico),
    "olhar": (3.0, FPS_OCIO, True, _ocio_olhar),
    "curioso": (2.5, FPS_OCIO, True, _ocio_curioso),
    "observar": (2.0, FPS_OCIO, True, _ocio_observar),
    "dancar": (2.0, FPS_OCIO, True, _ocio_dancar),
    "sono": (2.6, FPS_OCIO, True, _ocio_sono),
}
RISADAS = ("risada", "gargalhada", "risada_malvada", "risada_psico")
OCIOSAS = ("olhar", "curioso", "observar", "dancar", "sono")


def _quadros_anim(anim):
    dur, fps, loop, _fn = _ANIMS[anim]
    return max(1, int(round(dur * fps)))


def _duracao_anim(anim):
    dur, fps, loop, _fn = _ANIMS[anim]
    return dur if loop else _quadros_anim(anim) / fps


# Ajuste fixo por modelo/tilt usado em TODOS os quadros da interface (parado,
# giro, risada, ócio): reserva espaço embaixo pra mandíbula abrir e pras
# inclinações, assim a caveira não muda de tamanho nem "pula" entre animações.
_INFO_AJUSTE_CACHE = {}


def _info_ajuste_anim(nome, tilt):
    chave = (nome, round(tilt, 3))
    info = _INFO_AJUSTE_CACHE.get(chave)
    if info is None:
        pontos, info_base = obter_modelo_tilt(nome, tilt)
        if nome.startswith("capuz"):
            poses = (_aplicar_pose(pontos, 0.0, 0.0, 0.0, MANDIBULA_MAX),)
        else:
            poses = []
            for roll in (-0.21, 0.21):
                for pitch in (-0.21, 0.21):
                    poses.append(_aplicar_pose(pontos, 0.0, pitch, roll, MANDIBULA_MAX))
        r_max, y_min, y_max = 0.0, 9e9, -9e9
        for pose in poses:
            for (x, y, z, _nx, _ny, _nz, _fam) in pose:
                r = math.hypot(x, z)
                if r > r_max:
                    r_max = r
                if y < y_min:
                    y_min = y
                if y > y_max:
                    y_max = y
        info = {
            "r_max": r_max * 1.015 + 0.005,
            "y_min": y_min - 0.02,
            "y_max": y_max + 0.02,
            "n": info_base["n"],
        }
        _INFO_AJUSTE_CACHE[chave] = info
    return info


# -------------------------------- áudio ------------------------------------

_AUDIO_TRAVA = threading.Lock()
_AUDIO_WAV = [None]      # Path do wav gerado, False se não deu, None se ainda não tentou
_AUDIO_PROC = [None]     # processo tocando (fallback POSIX)


def _gerar_wav_risada(caminho: Path) -> None:
    # Gargalhada sintetizada: 7 "ha" com tom caindo, sopro no início e pausas.
    taxa = 22050
    rng = random.Random(7)
    amostras = []
    silabas = 7
    for i in range(silabas):
        dur = 0.24 if i == silabas - 1 else 0.115 + 0.012 * i
        pausa = 0.0 if i == silabas - 1 else 0.035
        f0 = 235.0 - 17.0 * i
        n = int(dur * taxa)
        fase = 0.0
        for j in range(n):
            tj = j / taxa
            u = tj / dur
            env = min(1.0, tj / 0.012) * math.exp(-2.1 * u) * (1.0 - 0.35 * u)
            if tj < 0.018:
                env += 0.30 * (1.0 - tj / 0.018)
            f = f0 * (1.0 - 0.16 * u) + 3.0 * math.sin(TAU * 28.0 * tj)
            fase += TAU * f / taxa
            s = (0.55 * math.sin(fase) + 0.42 * math.sin(2 * fase) + 0.30 * math.sin(3 * fase)
                 + 0.18 * math.sin(4 * fase) + 0.12 * math.sin(5 * fase) + 0.08 * math.sin(6 * fase))
            ruido = rng.uniform(-1.0, 1.0) * (0.18 if tj < 0.02 else 0.03)
            v = max(-1.0, min(1.0, (s * 0.55 + ruido) * env * 0.8))
            amostras.append(int(v * 30000))
        amostras.extend([0] * int(pausa * taxa))
    dados = struct.pack("<" + "h" * len(amostras), *amostras)
    cabecalho = (b"RIFF" + struct.pack("<I", 36 + len(dados)) + b"WAVEfmt "
                 + struct.pack("<IHHIIHH", 16, 1, 1, taxa, taxa * 2, 2, 16)
                 + b"data" + struct.pack("<I", len(dados)))
    temporario = caminho.with_suffix(".tmp")
    temporario.write_bytes(cabecalho + dados)
    os.replace(temporario, caminho)


def _preparar_audio_risada():
    if _AUDIO_WAV[0] is not None:
        return _AUDIO_WAV[0] or None
    if os.environ.get("CELULAR_USB_MUDO"):
        _AUDIO_WAV[0] = False
        return None
    with _AUDIO_TRAVA:
        if _AUDIO_WAV[0] is not None:
            return _AUDIO_WAV[0] or None
        try:
            caminho = Path(tempfile.gettempdir()) / "celular_usb_risada_v1.wav"
            if not (caminho.is_file() and caminho.stat().st_size > 1000):
                _gerar_wav_risada(caminho)
            _AUDIO_WAV[0] = caminho
        except Exception:
            _AUDIO_WAV[0] = False
    return _AUDIO_WAV[0] or None


def _tocar_audio_risada():
    caminho = _preparar_audio_risada()
    if not caminho:
        return
    if IS_WINDOWS:
        try:
            import winsound
            winsound.PlaySound(str(caminho), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            return
        except Exception:
            pass
    for player, argumentos in (
        ("termux-media-player", ["play", str(caminho)]),
        ("paplay", [str(caminho)]),
        ("aplay", ["-q", str(caminho)]),
        ("ffplay", ["-nodisp", "-autoexit", "-loglevel", "quiet", str(caminho)]),
    ):
        exe = shutil.which(player)
        if not exe:
            continue
        try:
            _AUDIO_PROC[0] = subprocess.Popen(
                [exe] + argumentos, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL, creationflags=CRIAR_FLAGS,
            )
            return
        except OSError:
            continue


def _parar_audio_risada():
    proc = _AUDIO_PROC[0]
    _AUDIO_PROC[0] = None
    if proc is not None:
        try:
            if proc.poll() is None:
                proc.terminate()
        except OSError:
            pass
    if IS_WINDOWS:
        try:
            import winsound
            winsound.PlaySound(None, 0)
        except Exception:
            pass


# --------------------- quadros pré-calculados em segundo plano -------------

# Quadros do giro 360° e das animações (risada/ócio) são montados em background
# e guardados compactos (2 bytes por célula) pra interface não travar.
_FRAME0_CACHE = {}
_FRAMES_GIRO_CACHE = {}
_FRAMES_PENDENTES = set()
_FRAMES_FALHOU = set()
_FILA_GIRO = []
_FILA_GIRO_TRAVA = threading.Lock()
_FILA_GIRO_ATIVA = [False]
# Fica True enquanto a interface está exibindo um giro; as threads de fundo
# esperam o giro terminar antes de continuar (senão disputam o interpretador).
_GIRO_EM_ANDAMENTO = [False]

_ANIM_CACHE = {}
_ANIM_PENDENTES = set()
_ANIM_FALHOU = set()
_FILA_ANIM = []
_FILA_ANIM_TRAVA = threading.Lock()
_FILA_ANIM_ATIVA = [False]
_ANIM_ATIVO = [None]


def _chave_frames(nome, cols, linhas, tilt):
    return (nome, round(tilt, 3), cols, linhas)


def _chave_anim(nome, cols, linhas, tilt, anim):
    return (nome, round(tilt, 3), cols, linhas, anim)


def _quadro_parado(nome, cols, linhas, tilt=TILT_CAVEIRA):
    chave = _chave_frames(nome, cols, linhas, tilt)
    frames = _FRAMES_GIRO_CACHE.get(chave)
    if frames is not None:
        return frames[0]
    quadro = _FRAME0_CACHE.get(chave)
    if quadro is not None:
        return quadro
    pontos, _info = obter_modelo_tilt(nome, tilt)
    cv, _ = desenhar_pontos(pontos, cols, linhas, _info_ajuste_anim(nome, tilt), 0.0)
    quadro = _compactar(cv, _PALETAS_OSSO)
    _FRAME0_CACHE[chave] = quadro
    return quadro


def _trabalho_giro():
    # Thread única: monta os 24 quadros de cada modelo em sequência.
    while True:
        with _FILA_GIRO_TRAVA:
            if not _FILA_GIRO:
                _FILA_GIRO_ATIVA[0] = False
                return
        # pausa curta pra interface perceber o modelo pronto e começar o giro
        # (se houver giro rodando, espera ele terminar antes do próximo modelo)
        time.sleep(0.06)
        while _GIRO_EM_ANDAMENTO[0]:
            time.sleep(0.03)
        with _FILA_GIRO_TRAVA:
            if not _FILA_GIRO:
                _FILA_GIRO_ATIVA[0] = False
                return
            nome, cols, linhas, tilt = _FILA_GIRO.pop(0)
        chave = _chave_frames(nome, cols, linhas, tilt)
        try:
            quadro0 = _quadro_parado(nome, cols, linhas, tilt)
            pontos, _info = obter_modelo_tilt(nome, tilt)
            info = _info_ajuste_anim(nome, tilt)
            frames = [quadro0]
            for k in range(1, N_QUADROS_GIRO):
                cv, _ = desenhar_pontos(pontos, cols, linhas, info,
                                        angulo=TAU * k / N_QUADROS_GIRO)
                frames.append(_compactar(cv, _PALETAS_OSSO))
            _FRAMES_GIRO_CACHE[chave] = frames
        except Exception:
            _FRAMES_FALHOU.add(chave)
        finally:
            _FRAMES_PENDENTES.discard(chave)


def _preparar_frames_giro(nome, cols, linhas, tilt=TILT_CAVEIRA):
    # Enfileira a montagem dos quadros do giro desse modelo/tamanho.
    chave = _chave_frames(nome, cols, linhas, tilt)
    if chave in _FRAMES_GIRO_CACHE or chave in _FRAMES_PENDENTES or chave in _FRAMES_FALHOU:
        return
    _FRAMES_PENDENTES.add(chave)
    with _FILA_GIRO_TRAVA:
        _FILA_GIRO.append((nome, cols, linhas, tilt))
        iniciar = not _FILA_GIRO_ATIVA[0]
        _FILA_GIRO_ATIVA[0] = True
    if iniciar:
        threading.Thread(target=_trabalho_giro, daemon=True, name="giro-caveira").start()


def _purgar_anim(manter):
    # Limita o cache das animações aos últimos conjuntos (modelo/tamanho).
    grupos = []
    for chave in _ANIM_CACHE:
        g = chave[:4]
        if g not in grupos:
            grupos.append(g)
    while len(grupos) > 6:
        velho = grupos.pop(0)
        if velho == manter:
            grupos.append(velho)
            break
        for chave in [c for c in _ANIM_CACHE if c[:4] == velho]:
            _ANIM_CACHE.pop(chave, None)
        for chave in [c for c in _ANIM_FALHOU if c[:4] == velho]:
            _ANIM_FALHOU.discard(chave)


def _trabalho_anim():
    # Thread única: monta os quadros das animações (risadas e ócios) do modelo
    # que está na tela; pausa se o giro 360° começar (pra não derrubar o FPS).
    while True:
        with _FILA_ANIM_TRAVA:
            if not _FILA_ANIM:
                _FILA_ANIM_ATIVA[0] = False
                return
            nome, cols, linhas, tilt, anim = _FILA_ANIM.pop(0)
        chave = _chave_anim(nome, cols, linhas, tilt, anim)
        ativo = _ANIM_ATIVO[0]
        if ativo is not None and ativo != (nome, cols, linhas, round(tilt, 3)):
            _ANIM_PENDENTES.discard(chave)
            continue
        interrompeu = False
        try:
            pontos, _info = obter_modelo_tilt(nome, tilt)
            info = _info_ajuste_anim(nome, tilt)
            _dur, fps, loop, fn = _ANIMS[anim]
            n = _quadros_anim(anim)
            dur = _duracao_anim(anim)
            frames = []
            for i in range(n):
                if _GIRO_EM_ANDAMENTO[0]:
                    interrompeu = True
                    break
                t = (dur * i / n) if loop else (i / fps)
                yaw, pitch, roll, mand = fn(t)
                if nome.startswith("capuz"):
                    # no capuz a cabeça fica parada (o código nos olhos não pode
                    # sair do lugar): só a mandíbula abre/fecha.
                    yaw, pitch, roll = 0.0, 0.0, 0.0
                pose = _aplicar_pose(pontos, yaw, pitch, roll, mand)
                cv, _ = desenhar_pontos(pose, cols, linhas, info, 0.0)
                frames.append(_compactar(cv, _PALETAS_OSSO))
            if not interrompeu:
                _ANIM_CACHE[chave] = frames
                _purgar_anim(chave[:4])
        except Exception:
            if not interrompeu:
                _ANIM_FALHOU.add(chave)
        if interrompeu:
            with _FILA_ANIM_TRAVA:
                _FILA_ANIM.insert(0, (nome, cols, linhas, tilt, anim))
            time.sleep(0.03)
        else:
            _ANIM_PENDENTES.discard(chave)


def _preparar_animacoes(nome, cols, linhas, tilt=TILT_CAVEIRA):
    # Enfileira as animações do modelo atual (no capuz só as risadas, pois a
    # cabeça fica parada e o que anima é a mandíbula + o código nos olhos).
    chave_grupo = (nome, cols, linhas, round(tilt, 3))
    _ANIM_ATIVO[0] = chave_grupo
    anims = RISADAS if nome.startswith("capuz") else (RISADAS + OCIOSAS)
    for anim in anims:
        chave = _chave_anim(nome, cols, linhas, tilt, anim)
        if chave in _ANIM_CACHE or chave in _ANIM_PENDENTES or chave in _ANIM_FALHOU:
            continue
        _ANIM_PENDENTES.add(chave)
        with _FILA_ANIM_TRAVA:
            _FILA_ANIM.append((nome, cols, linhas, tilt, anim))
            iniciar = not _FILA_ANIM_ATIVA[0]
            _FILA_ANIM_ATIVA[0] = True
        if iniciar:
            threading.Thread(target=_trabalho_anim, daemon=True, name="anim-caveira").start()


# ---------------------- utilitários de texto e molduras --------------------

def _limpar_saida_tui(texto):
    # Tira códigos ANSI e normaliza quebras de linha/tabulação pra mostrar
    # a saída das ações dentro das janelas.
    texto = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", texto or "")
    texto = texto.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    return texto


def _quebrar_linhas(texto, largura):
    largura = max(4, int(largura))
    saida = []
    for linha in _limpar_saida_tui(texto).split("\n"):
        if not linha:
            saida.append("")
            continue
        pedacos = textwrap.wrap(linha, width=largura, replace_whitespace=False,
                                drop_whitespace=False, break_long_words=True,
                                break_on_hyphens=False)
        saida.extend(pedacos or [""])
    while len(saida) > 1 and saida[-1] == "":
        saida.pop()
    return saida


def _cor_linha(linha):
    s = linha.lstrip()
    if s.startswith("✔"):
        return COR_VERDE
    if s.startswith("✘") or "Exception" in s or "Error:" in s:
        return COR_VERMELHO
    if s.startswith("!"):
        return 214
    return COR_TEXTO


def _projetar(x, y, z, s, cx, cy, angulo=0.0, tilt=0.0):
    # Projeta um ponto do modelo (mesma matemática de desenhar_pontos).
    ca, sa = math.cos(angulo), math.sin(angulo)
    ct, st = math.cos(tilt), math.sin(tilt)
    xr = x * ca + z * sa
    zr = -x * sa + z * ca
    yr = y * ct - zr * st
    return cx + s * xr, cy - s * yr


def _barra_selecao(grade, y, x_ini, largura, partes, recuo=1, flash=False, pulso=None):
    # Barra de seleção com relevo 3D e cores do tema atual.
    # No "flash" (Enter) acende; fora disso o marcador esquerdo pulsa devagar.
    if not (0 <= y < len(grade)) or largura <= 0:
        return
    alvo = grade[y]
    if x_ini < 0:
        x_ini = 0
    fim = min(len(alvo), x_ini + largura)
    if x_ini >= fim:
        return
    tema = _tema()
    if flash:
        bg = tema["acento"]
        fundo = tema["brilho"]
        borda_dir = tema["acento_escuro"]
    else:
        bg = tema["acento_escuro"]
        if pulso is None:
            pulso = (int(time.monotonic() * 2.0) % 2 == 0)
        fundo = tema["acento"] if pulso else tema["secao"]
        borda_dir = tema["acento_profundo"]
    for c in range(x_ini, fim):
        alvo[c] = (" ", None, bg)
    alvo[x_ini] = ("▐", fundo, bg)
    if fim - 1 > x_ini:
        alvo[fim - 1] = ("▐", borda_dir, bg)
    col = x_ini + recuo
    for texto, fg in partes:
        if flash:
            fg = 16
        for ch in texto:
            if col >= fim - 1:
                return
            alvo[col] = (ch, fg if ch != " " else None, bg)
            col += 1


def _desenhar_scrollbar(grade, x, y0, altura, total, visivel, pos, cor=None):
    # Barra de rolagem fina (trilho + polegar) na coluna x.
    if altura <= 0 or total <= visivel or not grade:
        return
    larg = len(grade[0])
    if not (0 <= x < larg):
        return
    tema = _tema()
    for r in range(y0, min(len(grade), y0 + altura)):
        grade[r][x] = ("│", tema["acento_profundo"], None)
    tam = max(1, int(round(altura * visivel / max(1, total))))
    max_pos = max(1, total - visivel)
    ini = int(round((altura - tam) * max(0, min(pos, max_pos)) / max_pos))
    for r in range(y0 + ini, min(y0 + altura, y0 + ini + tam)):
        grade[r][x] = ("█", cor or tema["acento"], None)


class TUI:
    # Interface em tela cheia: fundo preto, caveiras 3D em pontos e menu.

    def __init__(self, serial, info, itens=None, adb=None):
        self.serial = serial
        self.info = info
        self.itens = list(itens or ITENS_MENU)
        self.adb = adb
        self._saida = sys.stdout

        self.aba = 0
        self.selecao = 0
        self.giro_fila = 1
        self.giro_ativo = False
        self.giro_t0 = 0.0
        self.giro_quadro = 0
        agora = time.monotonic()
        self._ultimo_agora = agora
        self._codigo_t0 = agora
        self._codigo_passo = -1
        self._buf = b""
        self._sujo = True
        self._scroll = 0
        self._cache_capuz = {}
        self._flash = False
        self._frames_pedidos = None
        self._toast_texto = ""
        self._toast_t0 = 0.0
        self._risada_flash_t0 = -99.0
        self._em_modal = False
        self._glitch_t0 = -99.0
        self._glitch_dur = 0.0
        self._glitch_forca = 0

        # preferências visuais (tema, efeitos etc.)
        prefs = _prefs_ui_efetivas()
        self.tema = prefs["tema"]
        _TEMA_ATUAL[0] = self.tema
        self.intensidade = prefs["intensidade"]
        self.fundo = prefs["fundo"]
        self.moldura = prefs["moldura"]
        self.hud = prefs["hud"]
        self.scanlines = prefs["scanlines"]
        self.aura = prefs["aura"]
        self.glitch = prefs["glitch"]
        som_ligado = not os.environ.get("CELULAR_USB_MUDO")
        self.som = som_ligado and prefs["som"]
        self.intervalo_risada = prefs["intervalo_risada"]
        self.risada_auto = prefs["risada_auto"]

        # animações: a caveira começa em ócio e dá risada de 12 em 12s
        self._risada_proxima = agora + self.intervalo_risada
        self._risada_indice = -1
        self._ocio_indice = -1
        self._anim = None
        self._anim_modo = None
        self._anim_t0 = agora
        self._anim_quadro = -1
        self._risada_passo = -1
        self._anim_ignorar = False
        self._iniciar_anim("ocio", agora)
        if self.som:
            threading.Thread(target=_preparar_audio_risada, daemon=True, name="audio-risada").start()

        # linhas do menu (seções, espaços e itens)
        self.rows = []
        self._linha_do_item = {}
        secao_vista = None
        for idx, (_ident, secao, _rotulo, _dica) in enumerate(self.itens):
            if secao is None:
                if self.rows:
                    self.rows.append(("espaco", None))
            elif secao != secao_vista:
                if self.rows:
                    self.rows.append(("espaco", None))
                self.rows.append(("secao", secao))
                secao_vista = secao
            self._linha_do_item[idx] = len(self.rows)
            self.rows.append(("item", idx))

    # ------------------------------- estado --------------------------------

    def _salvar_ui(self):
        _salvar_prefs_ui({
            "tema": self.tema,
            "intensidade": self.intensidade,
            "fundo": self.fundo,
            "particulas": self.fundo != "nenhum",
            "moldura": self.moldura,
            "hud": self.hud,
            "scanlines": self.scanlines,
            "aura": self.aura,
            "glitch": self.glitch,
            "som": (True if os.environ.get("CELULAR_USB_MUDO") else self.som),
            "intervalo_risada": self.intervalo_risada if self.risada_auto else 0,
            "risada_auto": self.risada_auto,
        })

    def _toast(self, texto):
        self._toast_texto = str(texto)
        self._toast_t0 = time.monotonic()
        self._sujo = True

    def _disparar_glitch(self, forca=1):
        if not self.glitch:
            return
        self._glitch_t0 = time.monotonic()
        self._glitch_forca = max(1, int(forca))
        self._glitch_dur = 0.09 + 0.04 * self._glitch_forca
        self._sujo = True

    def _definir_tema(self, indice, salvar=True, glitch=True):
        self.tema = int(indice) % len(TEMAS_UI)
        _TEMA_ATUAL[0] = self.tema
        if salvar:
            self._salvar_ui()
        if glitch:
            self._disparar_glitch(1)
        self._toast("✦ Tema: " + _tema()["nome"] + " — " + _tema()["desc"])
        self._sujo = True

    def _proximo_tema(self, passo=1):
        self._definir_tema(self.tema + passo)

    def _ciclar_fundo(self, passo=1):
        i = NOMES_FUNDOS.index(self.fundo) if self.fundo in NOMES_FUNDOS else 0
        self.fundo = NOMES_FUNDOS[(i + passo) % len(NOMES_FUNDOS)]
        self._salvar_ui()
        self._toast("✦ Fundo: " + _nome_fundo(self.fundo))
        self._sujo = True

    def _alternar_particulas(self):
        # compatibilidade: alterna entre brasas e nenhum
        self.fundo = "brasas" if self.fundo == "nenhum" else "nenhum"
        self._salvar_ui()
        self._toast("✦ Fundo: " + _nome_fundo(self.fundo))
        self._sujo = True

    def _ciclar_intensidade(self, passo=1):
        i = INTENSIDADES.index(self.intensidade) if self.intensidade in INTENSIDADES else 0
        self.intensidade = INTENSIDADES[(i + passo) % len(INTENSIDADES)]
        self._salvar_ui()
        self._toast("✧ Intensidade: " + self.intensidade)
        self._sujo = True

    def _ciclar_moldura(self, passo=1):
        self.moldura = (self.moldura + passo) % len(MOLDURAS)
        self._salvar_ui()
        self._disparar_glitch(1)
        self._toast("▣ Moldura: " + MOLDURAS[self.moldura]["nome"])
        self._sujo = True

    def _alternar_scanlines(self):
        self.scanlines = not self.scanlines
        self._salvar_ui()
        self._toast("▤ Scanlines: " + ("ligadas" if self.scanlines else "desligadas"))
        self._sujo = True

    def _alternar_hud(self):
        self.hud = not self.hud
        self._salvar_ui()
        self._toast("▬ HUD no topo: " + ("ligado" if self.hud else "desligado"))
        self._sujo = True

    def _alternar_aura(self):
        self.aura = not self.aura
        self._salvar_ui()
        self._toast("✧ Aura 3D: " + ("ligada" if self.aura else "desligada"))
        self._sujo = True

    def _alternar_glitch(self):
        self.glitch = not self.glitch
        self._salvar_ui()
        self._toast("⚡ Glitch: " + ("ligado" if self.glitch else "desligado"))
        self._sujo = True

    def _alternar_som(self):
        if os.environ.get("CELULAR_USB_MUDO"):
            self._toast("♪ Som bloqueado por CELULAR_USB_MUDO")
            return
        self.som = not self.som
        if not self.som:
            _parar_audio_risada()
        else:
            threading.Thread(target=_preparar_audio_risada, daemon=True, name="audio-risada").start()
        self._salvar_ui()
        self._toast("♪ Som da risada: " + ("ligado" if self.som else "desligado"))
        self._sujo = True

    def _rotulo_risada(self):
        if not self.risada_auto:
            return "desligada"
        return f"a cada {int(round(self.intervalo_risada))}s"

    def _ciclar_intervalo_risada(self):
        if not self.risada_auto:
            self.risada_auto = True
            self.intervalo_risada = INTERVALOS_CICLO[0]
        else:
            i = (INTERVALOS_CICLO.index(self.intervalo_risada)
                 if self.intervalo_risada in INTERVALOS_CICLO else 0)
            if i >= len(INTERVALOS_CICLO) - 1:
                self.risada_auto = False
            else:
                self.intervalo_risada = INTERVALOS_CICLO[i + 1]
        if self.risada_auto:
            self._risada_proxima = time.monotonic() + self.intervalo_risada
        self._salvar_ui()
        self._toast("♪ Risada automática: " + self._rotulo_risada())
        self._sujo = True

    def _resumo_tema(self):
        return _tema()["nome"] + " — " + _tema()["desc"]

    def _emitir_toast(self, grade, larg, alt, agora):
        if not self._toast_texto or self._em_modal:
            return
        idade = agora - self._toast_t0
        if idade > 2.4 or alt < 3 or larg < 20:
            return
        texto = self._toast_texto
        if idade > 1.8:
            texto = texto[: max(0, len(texto) - int((idade - 1.8) * 10) - 1)]
        if not texto:
            return
        fg = 231 if idade < 1.2 else (247 if idade < 1.9 else 240)
        texto = texto[: max(0, larg - 6)]
        _colar(grade, 1, max(2, larg - len(texto) - 3), texto, fg)

    def _desenhar_brasas(self, grade, larg, alt, agora, tema):
        total = {"leve": 12, "normal": 22, "turbo": 38}.get(self.intensidade, 12)
        # brasas subindo devagar nos espaços vazios (não cobre texto/skull)
        for i in range(total):
            fase = i * 1.731 + 0.37
            x = int((0.5 + 0.47 * math.sin(agora * 0.12 + fase)) * max(1, larg - 2)) + 1
            ciclo = (agora * 0.055 + i * 0.137) % 1.0
            y = int((alt - 4) * (1.0 - ciclo)) + 2
            if not (2 <= y <= alt - 3 and 1 <= x <= larg - 2):
                continue
            brilho = 0.5 + 0.5 * math.sin(agora * 1.7 + fase)
            if brilho < 0.22:
                continue
            if brilho < 0.55:
                ch, cor = "·", tema["acento_profundo"]
            elif brilho < 0.82:
                ch, cor = "•", tema["acento_escuro"]
            else:
                ch, cor = "•", tema["acento"]
            if grade[y][x][0] == " " and grade[y][x][2] is None:
                grade[y][x] = (ch, cor, None)

    def _desenhar_matrix(self, grade, larg, alt, agora, tema):
        if alt < 8 or larg < 14:
            return
        passo = {"leve": 6, "normal": 4, "turbo": 2}.get(self.intensidade, 6)
        base = "0123456789abcdef#%&@$"
        topo, base_y = 2, alt - 3
        altura = max(1, base_y - topo + 1)
        paleta = (tema["acento_profundo"], tema["acento_escuro"], tema["acento"],
                  tema["secao"], tema["brilho"])
        for i, x in enumerate(range(2, larg - 2, passo)):
            vel = 2.6 + ((i * 7) % 5) * 0.8
            cabeca = int((agora * vel + i * 4.3) % (altura + 5)) + topo
            cauda = 3 + (i % 4)
            for k in range(cauda):
                y = cabeca - k
                if y < topo or y > base_y:
                    continue
                if grade[y][x][0] != " " or grade[y][x][2] is not None:
                    continue
                idx = (i * 5 + k * 3 + int(agora * (5 + (i % 3)))) % len(base)
                if k == 0:
                    cor = paleta[4]
                elif k == 1:
                    cor = paleta[3]
                elif k == 2:
                    cor = paleta[2]
                elif k == 3:
                    cor = paleta[1]
                else:
                    cor = paleta[0]
                grade[y][x] = (base[idx], cor, None)

    def _desenhar_estrelas(self, grade, larg, alt, agora, tema):
        if alt < 8 or larg < 14:
            return
        n = {"leve": 16, "normal": 30, "turbo": 52}.get(self.intensidade, 16)
        topo, base_y = 2, alt - 3
        faixa_x = max(1, larg - 5)
        faixa_y = max(1, base_y - topo + 1)
        for i in range(n):
            x = 2 + (i * 37 + i * i * 11 + 5) % faixa_x
            y = topo + (i * 53 + i * i * 7) % faixa_y
            pulso = 0.5 + 0.5 * math.sin(agora * (0.8 + (i % 5) * 0.27) + i * 1.93)
            if pulso < 0.34:
                continue
            if grade[y][x][0] != " " or grade[y][x][2] is not None:
                continue
            if pulso > 0.88:
                ch, cor = "✦", tema["brilho"]
            elif pulso > 0.68:
                ch, cor = "✧", tema["secao"]
            elif pulso > 0.5:
                ch, cor = "·", 248
            else:
                ch, cor = "·", 240
            grade[y][x] = (ch, cor, None)

    def _desenhar_brilho_fundo(self, grade, larg, alt, agora):
        tema = _tema()
        # linha pontilhada fina abaixo do HUD
        if alt > 10:
            for c in range(2, larg - 2, 4):
                if grade[1][c][0] == " " and grade[1][c][2] is None:
                    grade[1][c] = ("·", 236, None)
        if self.scanlines and alt > 8:
            for r in range(2, alt - 2, 2):
                for c in range(1, larg - 1, 3):
                    if grade[r][c][0] == " " and grade[r][c][2] is None:
                        grade[r][c] = ("·", 235, None)
        if self.fundo == "brasas":
            self._desenhar_brasas(grade, larg, alt, agora, tema)
        elif self.fundo == "matrix":
            self._desenhar_matrix(grade, larg, alt, agora, tema)
        elif self.fundo == "estrelas":
            self._desenhar_estrelas(grade, larg, alt, agora, tema)

    def _desenhar_aura(self, grade, larg, alt, agora):
        # Faíscas 3D girando em volta da caveira enquanto ela ri ou gira.
        if not self.aura:
            return
        rindo = self._anim_modo == "risada"
        girando = self.giro_ativo
        if not (rindo or girando) or alt < 12 or larg < 30:
            return
        tema = _tema()
        if self._aba_tem_menu():
            topo, alt_util, skull_cols, _mc, _ml = self._layout_caveira(larg, alt)
            larg_vis = min(skull_cols, max(0, larg - 1))
            cx = 1 + larg_vis / 2.0
            cy = topo + alt_util / 2.0
            rx = larg_vis * 0.5 + 2.0
            ry = alt_util * 0.5 + 1.0
        else:
            topo = 2
            alt_util = max(4, alt - 5)
            cols_util = max(24, larg - 4)
            larg_vis = min(cols_util, max(0, larg - 2))
            cx = 2 + larg_vis / 2.0
            cy = topo + alt_util / 2.0
            rx = larg_vis * 0.5 + 1.0
            ry = alt_util * 0.5 + 1.0
        paleta = (tema["acento"], tema["secao"], tema["brilho"], tema["acento_escuro"])
        giro = agora * (1.6 if girando else 1.1)
        for anel, (fx, fy) in enumerate(((1.0, 1.0), (1.14, 1.1))):
            n = 16 if anel == 0 else 12
            for k in range(n):
                ang = TAU * k / n + giro * (1.0 if anel == 0 else -0.7)
                pulso = 0.5 + 0.5 * math.sin(agora * 4.2 + k * 1.9 + anel)
                if pulso < 0.25 + anel * 0.12:
                    continue
                x = int(round(cx + rx * fx * math.cos(ang)))
                y = int(round(cy + ry * fy * math.sin(ang) * 0.62))
                if not (1 <= y <= alt - 3 and 1 <= x < larg - 1):
                    continue
                if grade[y][x][0] != " " or grade[y][x][2] is not None:
                    continue
                if pulso > 0.8:
                    ch, cor = "✦", paleta[0]
                elif pulso > 0.55:
                    ch, cor = "✧", paleta[1]
                else:
                    ch, cor = "·", paleta[3]
                grade[y][x] = (ch, cor, None)

    def _aplicar_glitch(self, grade, larg, alt, agora):
        # Efeito glitch: ruído em faixas e, no modo forte, linhas tremendo.
        dt = agora - self._glitch_t0
        if dt < 0.0 or dt > self._glitch_dur or alt < 8 or larg < 20:
            return
        forca = self._glitch_forca
        rng = random.Random(int(agora * 47) * 131 + forca * 17 + int(self._glitch_t0 * 1000) % 997)
        tema = _tema()
        for _ in range(1 + forca * 2):
            y = rng.randrange(2, alt - 2)
            x = rng.randrange(1, max(2, larg - 7))
            w = rng.randrange(3, 9)
            for c in range(x, min(larg - 1, x + w)):
                if rng.random() < 0.42:
                    ch = rng.choice("░▒▓#%&@")
                    cor = rng.choice((tema["acento"], tema["secao"],
                                      tema["acento_escuro"], tema["brilho"]))
                    grade[y][c] = (ch, cor, None)
        if forca >= 2:
            for _ in range(2):
                y = rng.randrange(3, max(4, alt - 3))
                desl = rng.choice((-2, -1, 1, 2))
                if desl > 0:
                    grade[y] = grade[y][-desl:] + grade[y][:-desl]
                else:
                    grade[y] = grade[y][-desl:] + grade[y][:desl]

    def _aba_tem_menu(self, aba=None):
        return ABAS[self.aba if aba is None else aba][2]

    def _layout_caveira(self, larg, alt):
        topo = 2
        alt_util = max(4, alt - 5)
        skull_cols = min(46, max(22, larg - 48))
        menu_col = skull_cols + 3
        menu_larg = max(16, larg - menu_col - 2)
        return topo, alt_util, skull_cols, menu_col, menu_larg

    def _solicitar_frames(self, larg, alt):
        _, alt_util, skull_cols, _mc, _ml = self._layout_caveira(larg, alt)
        nome = ABAS[self.aba][1]
        if self._aba_tem_menu():
            for modelo in ("normal", "chifres"):
                _preparar_frames_giro(modelo, skull_cols, alt_util)
            _preparar_animacoes(nome, skull_cols, alt_util, TILT_CAVEIRA)
        else:
            cols_util = max(24, larg - 4)
            alt_capuz = max(4, alt - 5)
            _preparar_animacoes(nome, cols_util, alt_capuz, TILT_CAPUZ)

    def _chave_giro(self, larg, alt):
        _, alt_util, skull_cols, _mc, _ml = self._layout_caveira(larg, alt)
        nome = ABAS[self.aba][1]
        return _chave_frames(nome, skull_cols, alt_util, TILT_CAVEIRA)

    def _iniciar_anim(self, modo, agora):
        if modo == "risada":
            self._risada_indice = (self._risada_indice + 1) % len(RISADAS)
            self._anim = RISADAS[self._risada_indice]
            self._anim_modo = "risada"
            self._risada_passo = -1
            self._risada_flash_t0 = agora
            if self.som:
                try:
                    _tocar_audio_risada()
                except Exception:
                    pass
        else:
            self._ocio_indice = (self._ocio_indice + 1) % len(OCIOSAS)
            self._anim = OCIOSAS[self._ocio_indice]
            self._anim_modo = "ocio"
        self._anim_t0 = agora
        self._anim_quadro = -1
        self._anim_ignorar = False
        self._sujo = True

    def _deslocar_tempos(self, dt):
        ignorar = self._anim_ignorar
        self._anim_ignorar = False
        if dt <= 0:
            return
        self._risada_proxima += dt
        if self._anim is not None and not ignorar:
            self._anim_t0 += dt
        if self.giro_ativo:
            self.giro_t0 += dt

    def _atualizar_animacao(self, agora, larg, alt):
        if self._anim is None or self._anim_modo is None:
            self._iniciar_anim("ocio", agora)
        if self._anim_modo == "ocio":
            if self.risada_auto and agora >= self._risada_proxima:
                self._risada_proxima = agora + self.intervalo_risada
                self._iniciar_anim("risada", agora)
            elif agora - self._anim_t0 >= _duracao_anim(self._anim):
                self._iniciar_anim("ocio", agora)
        elif self._anim_modo == "risada":
            if self.risada_auto and agora >= self._risada_proxima:
                self._risada_proxima = agora + self.intervalo_risada
            if agora - self._anim_t0 >= _duracao_anim(self._anim):
                self._iniciar_anim("ocio", agora)
        nome = ABAS[self.aba][1]
        _, alt_util, skull_cols, _mc, _ml = self._layout_caveira(larg, alt)
        frames = _ANIM_CACHE.get(_chave_anim(nome, skull_cols, alt_util, TILT_CAVEIRA, self._anim))
        if frames is None:
            if self._anim_quadro != -1:
                self._anim_quadro = -1
                self._sujo = True
            return
        n = len(frames)
        if self._anim_modo == "risada":
            q = int((agora - self._anim_t0) * FPS_RISADA)
            if q >= n:
                q = n - 1
            if q < 0:
                q = 0
        else:
            q = int((agora - self._anim_t0) / _duracao_anim(self._anim) * n) % n
        if q != self._anim_quadro:
            self._anim_quadro = q
            self._sujo = True

    def _atualizar(self, agora, larg, alt):
        dt = agora - self._ultimo_agora
        if dt < 0.0:
            dt = 0.0
        self._ultimo_agora = agora
        if self._aba_tem_menu():
            if self.giro_ativo:
                # giro 360° pausa os relógios da risada/ócio (o do giro não,
                # senão o giro nunca termina)
                self._risada_proxima += dt
                if self._anim is not None and not self._anim_ignorar:
                    self._anim_t0 += dt
                p = (agora - self.giro_t0) / DURACAO_GIRO
                if p >= 1.0:
                    self.giro_ativo = False
                    self.giro_quadro = 0
                    self._sujo = True
                else:
                    quadro = int(p * N_QUADROS_GIRO) % N_QUADROS_GIRO
                    if quadro != self.giro_quadro:
                        self.giro_quadro = quadro
                        self._sujo = True
            if not self.giro_ativo:
                if self.giro_fila > 0 and self._chave_giro(larg, alt) in _FRAMES_GIRO_CACHE:
                    self.giro_fila = max(0, self.giro_fila - 1)
                    self.giro_ativo = True
                    self.giro_t0 = agora
                    self.giro_quadro = 0
                    self._sujo = True
                else:
                    self._atualizar_animacao(agora, larg, alt)
        else:
            if self._anim_modo == "risada":
                if agora - self._anim_t0 >= _duracao_anim(self._anim):
                    self._anim_modo = None
                    self._anim = None
                    self._anim_quadro = -1
                    self._codigo_passo = -1
                    self._sujo = True
            if self._anim_modo != "risada" and self.risada_auto and agora >= self._risada_proxima:
                self._risada_proxima = agora + self.intervalo_risada
                self._iniciar_anim("risada", agora)
            if self._anim_modo == "risada":
                nome = ABAS[self.aba][1]
                cols_util = max(24, larg - 4)
                alt_util = max(4, alt - 5)
                frames = _ANIM_CACHE.get(_chave_anim(nome, cols_util, alt_util, TILT_CAPUZ, self._anim))
                if frames is not None:
                    q = int((agora - self._anim_t0) * FPS_RISADA)
                    if q >= len(frames):
                        q = len(frames) - 1
                    if q != self._anim_quadro:
                        self._anim_quadro = q
                        self._sujo = True
                passo_r = int((agora - self._anim_t0) / CODIGO_RISADA_INTERVALO)
                if passo_r != self._risada_passo:
                    self._risada_passo = passo_r
                    self._sujo = True
            else:
                passo = int((agora - self._codigo_t0) / CODIGO_INTERVALO)
                if passo != self._codigo_passo:
                    self._codigo_passo = passo
                    self._sujo = True
        if self.glitch and 0.0 <= (agora - self._glitch_t0) <= self._glitch_dur:
            self._sujo = True
        _GIRO_EM_ANDAMENTO[0] = self.giro_ativo

    def _ir_para_aba(self, nova, agora):
        if nova == self.aba or not (0 <= nova < len(ABAS)):
            return
        self.aba = nova
        self.giro_ativo = False
        self.giro_quadro = 0
        self._disparar_glitch(1)
        if self._aba_tem_menu():
            self.giro_fila = 1
            if self._anim is None or self._anim_modo is None:
                self._iniciar_anim("ocio", agora)
        else:
            self.giro_fila = 0
            self._codigo_t0 = agora
            self._codigo_passo = -1
            if self._anim_modo == "ocio":
                self._anim_quadro = -1
        self._sujo = True

    def _tratar(self, tecla, agora):
        if tecla == "sair" or tecla in ("q", "Q"):
            return 0
        if tecla in ("?", "h", "H"):
            resposta = self._ajuda()
            return 0 if resposta == "sair" else None
        if tecla == "t":
            self._proximo_tema(1)
            return None
        if tecla == "T":
            self._proximo_tema(-1)
            return None
        if tecla in ("p", "P"):
            self._ciclar_fundo(1 if tecla == "p" else -1)
            return None
        if tecla in ("m", "M"):
            self._alternar_som()
            return None
        if tecla in ("f", "F"):
            self._ciclar_moldura(1 if tecla == "f" else -1)
            return None
        if tecla in ("s", "S"):
            self._alternar_scanlines()
            return None
        if tecla in ("r", "R"):
            self._tocar_animacao("risada", ignorar=False)
            return None
        if tecla in ("g", "G"):
            self._tocar_animacao("girar")
            return None
        if tecla == "esc":
            if self.aba != 0:
                self._ir_para_aba(0, agora)
                return None
            return 0
        if tecla in ("direita", "tab"):
            self._ir_para_aba((self.aba + 1) % len(ABAS), agora)
            return None
        if tecla in ("esquerda", "shift_tab"):
            self._ir_para_aba((self.aba - 1) % len(ABAS), agora)
            return None
        if not self._aba_tem_menu():
            return None
        if tecla in ("baixo", "j", "J", "cima", "k", "K"):
            n = len(self.itens)
            passo = 1 if tecla in ("baixo", "j", "J") else -1
            self.selecao = (self.selecao + passo) % n
            self.giro_fila = min(self.giro_fila + 1, 2)
            self._disparar_glitch(1)
            self._sujo = True
            return None
        if tecla == "home":
            self.selecao = 0
            self._disparar_glitch(1)
            self._sujo = True
            return None
        if tecla == "end":
            self.selecao = len(self.itens) - 1
            self._disparar_glitch(1)
            self._sujo = True
            return None
        if tecla == "enter":
            ident = self.itens[self.selecao][0]
            if ident == 0:
                return 0
            if self.adb is None:
                return ident
            resposta = self._abrir_opcao(ident)
            return 0 if resposta == "sair" else None
        return None

    def _tocar_animacao(self, nome, ignorar=True):
        # Toca uma animação específica (ou o giro 360°) na aba atual.
        # ignorar=True: quem chamou foi um modal (o relógio da animação não
        # deve contar o tempo que a janela ficou aberta antes de fechar).
        agora = time.monotonic()
        if nome == "girar":
            if not self._aba_tem_menu():
                self._toast("⟳ Giro 360° só rola nas abas 01 e 02")
                self._sujo = True
                return
            self.giro_fila = max(self.giro_fila, 1)
            self._disparar_glitch(1)
            self._sujo = True
            return
        if nome not in _ANIMS:
            return
        if not self._aba_tem_menu() and nome not in RISADAS:
            self._toast("Essa animação só rola nas abas 01 e 02")
            self._sujo = True
            return
        if self._aba_tem_menu():
            self.giro_ativo = False
            self.giro_quadro = 0
        self._anim = nome
        self._anim_t0 = agora
        self._anim_quadro = -1
        self._anim_ignorar = bool(ignorar)
        if nome in RISADAS:
            self._anim_modo = "risada"
            self._risada_passo = -1
            self._risada_flash_t0 = agora
            if self.risada_auto and self.intervalo_risada > 0:
                self._risada_proxima = agora + self.intervalo_risada
            if self.som:
                try:
                    _tocar_audio_risada()
                except Exception:
                    pass
        else:
            self._anim_modo = "ocio"
        self._disparar_glitch(1)
        self._sujo = True

    def _ajuda(self):
        linhas = [
            "NAVEGAÇÃO PELO MENU",
            "  ↑ ↓ ou j k ......... troca a opção (e a caveira dá um giro 360°)",
            "  Home / End .......... primeira / última opção",
            "  PgUp / PgDn ......... pula 5 opções",
            "  Enter ............... abre a opção numa janela cmd 3D",
            "  ← → / Tab ........... troca de aba (01 CAVEIRA, 02 CHIFRES, 03 CAPUZ, 04 CAPUZ+)",
            "  Esc ................. volta pra aba 01 (na aba 01, sai)",
            "  q ................... sai do programa",
            "",
            "ATALHOS DE VISUAL (funcionam em qualquer aba)",
            "  t / T ............... próximo / tema anterior (8 temas)",
            "  p ................... troca o efeito de fundo (brasas, matrix, estrelas, nada)",
            "  f ................... troca a moldura das janelas (cmd, Redonda, Bloco, Dupla)",
            "  s ................... liga/desliga scanlines (listras de TV antiga)",
            "  m ................... liga/desliga o som da risada",
            "  r ................... manda a caveira rir agora (com áudio)",
            "  g ................... giro 360° em 3D na hora (abas 01 e 02)",
            "  ? ou h .............. esta ajuda",
            "",
            "ANIMAÇÕES & 3D",
            "  • A caveira ri sozinha de 12 em 12s (dá pra mudar no menu 23).",
            "  • 4 risadas: clássica, gargalhada, malvada e psicopata (com áudio).",
            "  • Ócios: olhar, curioso, observar, dançar e sono.",
            "  • Abas 03 e 04: caveira de capuz com código verde nos olhos;",
            "    no capuz a cabeça fica parada e o que anima é a mandíbula e o código.",
            "  • Menu 23–27 (seção VISUAL & ANIMAÇÕES): personalizar interface,",
            "    temas, efeitos de fundo/3D, tocar animações e trocar a moldura.",
            "",
            "DICA: as preferências ficam salvas em backup_celular/ui_preferencias.json.",
        ]
        if os.environ.get("CELULAR_USB_MUDO"):
            linhas.append("  (som bloqueado pela variável CELULAR_USB_MUDO)")
        self._em_modal = True
        try:
            resposta = self._janela_resultado(
                "Ajuda & atalhos", "\n".join(linhas), ok=True,
                cabecalho="✦ Central de ajuda")
        finally:
            self._em_modal = False
        self._sujo = True
        return resposta

    # ------------------------------ teclado --------------------------------

    def _processar_buffer_posix(self):
        chaves = []
        while self._buf:
            b = self._buf
            if b[0] == 0x1B:
                if len(b) == 1:
                    break  # pode ser ESC sozinho ou início de sequência de seta
                if b[1:2] in (b"[", b"O"):
                    i = 2
                    while i < len(b) and not (65 <= b[i] <= 90 or 97 <= b[i] <= 122 or b[i] == 126):
                        i += 1
                    if i >= len(b):
                        break  # sequência incompleta
                    final = chr(b[i])
                    seq = b[2:i].decode("ascii", "ignore")
                    self._buf = b[i + 1:]
                    nome = _MAPA_SETAS.get(final)
                    if nome is None and b[1:2] == b"[" and final == "~":
                        nome = _MAPA_ESPECIAIS.get(seq)
                    if nome:
                        chaves.append(nome)
                    continue
                self._buf = b[1:]
                chaves.append("esc")
                continue
            c = b[0]
            if c >= 0x80:
                # caractere UTF-8 (acentos etc.) vindo do teclado ou colado
                if c >= 0xF0:
                    n = 4
                elif c >= 0xE0:
                    n = 3
                elif c >= 0xC0:
                    n = 2
                else:
                    self._buf = b[1:]
                    continue
                if len(b) < n:
                    break
                try:
                    txt = b[:n].decode("utf-8")
                except UnicodeDecodeError:
                    txt = ""
                self._buf = b[n:]
                chaves.extend(list(txt))
                continue
            self._buf = b[1:]
            if c in (13, 10):
                chaves.append("enter")
            elif c == 9:
                chaves.append("tab")
            elif c == 3:
                chaves.append("sair")
            elif c in (127, 8):
                chaves.append("backspace")
            elif 32 <= c < 127:
                chaves.append(chr(c))
        return chaves

    def _teclas_posix(self, espera):
        import select
        if self._buf:
            chaves = self._processar_buffer_posix()
            if chaves:
                return chaves
        limite = time.monotonic() + espera
        chaves = []
        while True:
            restante = max(0.0, limite - time.monotonic())
            try:
                pronto, _, _ = select.select([sys.stdin], [], [], restante)
            except (OSError, ValueError):
                return chaves
            if not pronto:
                break
            try:
                dados = os.read(sys.stdin.fileno(), 64)
            except OSError:
                dados = b""
            if not dados:
                return ["sair"]
            self._buf += dados
            chaves += self._processar_buffer_posix()
            if chaves:
                return chaves
            if self._buf == b"\x1b" and time.monotonic() < limite:
                continue  # espera um instante pra ver se é seta
        if self._buf == b"\x1b":
            self._buf = b""
            chaves.append("esc")
        return chaves

    def _teclas_windows(self, espera):
        import msvcrt
        chaves = []
        fim = time.monotonic() + espera
        mapa_win = {"H": "cima", "P": "baixo", "K": "esquerda", "M": "direita",
                    "G": "home", "O": "end", "S": "delete", "I": "pgup", "Q": "pgdown"}
        while True:
            while msvcrt.kbhit():
                c = msvcrt.getwch()
                if c in ("\x00", "\xe0"):
                    c2 = msvcrt.getwch()
                    nome = mapa_win.get(c2)
                    if nome:
                        chaves.append(nome)
                elif c in ("\r", "\n"):
                    chaves.append("enter")
                elif c == "\t":
                    chaves.append("tab")
                elif c == "\x1b":
                    chaves.append("esc")
                elif c == "\x03":
                    chaves.append("sair")
                elif c in ("\b", "\x7f"):
                    chaves.append("backspace")
                elif c and ord(c) >= 32:
                    chaves.append(c)
            if chaves or time.monotonic() >= fim:
                return chaves
            time.sleep(0.008)

    def _ler_teclas(self, espera):
        if os.name == "nt":
            return self._teclas_windows(espera)
        return self._teclas_posix(espera)

    # ------------------------------- desenho -------------------------------

    def _dimensoes(self):
        larg, alt = _tamanho_terminal()
        return max(30, min(larg, 150)), max(10, min(alt, 52))

    def _desenhar_topo(self, grade, larg, alt, agora=None):
        if agora is None:
            agora = time.monotonic()
        tema = _tema()
        risada_recente = (agora - self._risada_flash_t0) < 0.35
        rotulos = [f"0{i + 1} {aba[0]}" for i, aba in enumerate(ABAS)]
        total = 2 + sum(len(r) + 5 for r in rotulos)
        if total <= larg:
            x = 2
            for i, rotulo in enumerate(rotulos):
                if i == self.aba:
                    marcador = "◉" if risada_recente and int(agora * 12) % 2 == 0 else "●"
                    _colar(grade, 0, x, marcador + " ", tema["acento"])
                    _colar(grade, 0, x + 2, rotulo, tema["brilho"])
                else:
                    _colar(grade, 0, x, "○ ", 238)
                    _colar(grade, 0, x + 2, rotulo, COR_DIM)
                x += len(rotulo) + 5
            x_fim = x
        else:
            # terminal estreito: mostra só a aba ativa e a posição (2/4)
            nome, _modelo, _menu, _desc = ABAS[self.aba]
            rotulo = f"0{self.aba + 1} {nome}"
            _colar(grade, 0, 2, "● ", tema["acento"])
            _colar(grade, 0, 4, rotulo, tema["brilho"])
            x = 4 + len(rotulo) + 2
            posicao = f"{self.aba + 1}/{len(ABAS)}"
            if x + len(posicao) <= larg - 1:
                _colar(grade, 0, x, posicao, COR_DIM)
                x += len(posicao) + 2
            x_fim = x

        # HUD à direita: modelo, bateria e relógio (o que couber)
        if self.hud:
            direita = []
            dir_info = f"{self.info.marca} {self.info.modelo}"
            if dir_info.strip():
                direita.append((dir_info, 240))
            nivel = None
            try:
                nivel = int(re.sub(r"\D", "", str(self.info.nivel_bateria or "")))
            except ValueError:
                nivel = None
            if nivel is not None:
                nivel = max(0, min(100, nivel))
                cheios = max(0, min(5, int(round(nivel / 20.0))))
                barras = "▰" * cheios + "▱" * (5 - cheios)
                cor_bat = COR_VERDE if nivel >= 60 else (214 if nivel >= 25 else 196)
                if "arreg" in (self.info.status_bateria or ""):
                    cor_bat = 46
                    barras = "~" + barras
                if getattr(self.info, "temp_bateria", "") and "°C" in self.info.temp_bateria:
                    direita.append((self.info.temp_bateria, 238))
                direita.append((f"{barras} {nivel}%", cor_bat))
            direita.append((time.strftime("%H:%M"), 250))
        else:
            dir_info = f"{self.info.marca} {self.info.modelo} · Android {self.info.android}"
            direita = [(dir_info, COR_DIM)]
        x = larg - 2
        espaco_livre = max(0, x - x_fim - 1)
        for texto, cor in direita:
            necessario = len(texto) + (2 if x < larg - 2 else 0)
            if (necessario > espaco_livre) or ((x - necessario) < x_fim + 1):
                continue
            if x < larg - 2:
                x -= 2
            x -= len(texto)
            _colar(grade, 0, x, texto, cor)
            espaco_livre = max(0, x - x_fim - 1)
        if larg > 12:
            grade[0][0] = ("▌", tema["acento"], None)
            grade[0][larg - 1] = ("▐", tema["acento_escuro"], None)

    def _desenhar_aba_caveira(self, grade, larg, alt, agora):
        topo, alt_util, skull_cols, menu_col, menu_larg = self._layout_caveira(larg, alt)
        nome = ABAS[self.aba][1]
        chave = _chave_frames(nome, skull_cols, alt_util, TILT_CAVEIRA)
        quadro = None
        if self.giro_ativo:
            frames = _FRAMES_GIRO_CACHE.get(chave)
            if frames is not None:
                quadro = frames[self.giro_quadro % len(frames)]
        if quadro is None and not self.giro_ativo and self._anim is not None and self._anim_quadro >= 0:
            frames = _ANIM_CACHE.get(_chave_anim(nome, skull_cols, alt_util, TILT_CAVEIRA, self._anim))
            if frames is not None:
                quadro = frames[self._anim_quadro % len(frames)]
        if quadro is None:
            quadro = _quadro_parado(nome, skull_cols, alt_util, TILT_CAVEIRA)

        largura = min(skull_cols, max(0, larg - 1))
        _colar_frame(grade, topo, 1, quadro, skull_cols, alt_util, largura, alt - 2 - topo)

        total = len(self.rows)
        sel_row = self._linha_do_item.get(self.selecao, 0)
        scroll = self._scroll
        scroll = max(0, min(scroll, max(0, total - alt_util)))
        if sel_row < scroll:
            scroll = sel_row
        elif sel_row >= scroll + alt_util:
            scroll = sel_row - alt_util + 1
        self._scroll = scroll

        y = topo
        for tipo, valor in self.rows[scroll: scroll + alt_util]:
            if y >= alt - 2:
                break
            if tipo == "secao":
                titulo_sec = "◆ " + valor
                _colar(grade, y, menu_col, titulo_sec, _tema()["secao"])
                _colar(grade, y, menu_col + len(titulo_sec) + 1,
                       "─" * max(0, menu_larg - len(titulo_sec) - 1), COR_LINHA)
            elif tipo == "item":
                ident, _secao, rotulo, _dica = self.itens[valor]
                sel = valor == self.selecao
                if sel:
                    # barra de seleção com relevo 3D (acende no Enter)
                    xb = max(1, menu_col - 1)
                    larg_b = min(menu_larg + 1, larg - xb - 1)
                    if larg_b > 0:
                        if self._flash:
                            _barra_selecao(grade, y, xb, larg_b,
                                           [(f"{ident:>2}", 16), (" ", 16), (rotulo, 16)],
                                           recuo=1, flash=True)
                        else:
                            _barra_selecao(grade, y, xb, larg_b,
                                           [(f"{ident:>2}", 224), (" ", COR_BRANCO), (rotulo, COR_BRANCO)],
                                           recuo=1)
                else:
                    _colar(grade, y, menu_col, f"{ident:>2}", COR_DIM)
                    _colar(grade, y, menu_col + 3, rotulo[: max(0, menu_larg - 3)], COR_TEXTO)
            y += 1

    def _obter_capuz(self, nome, cols, linhas):
        chave = (nome, round(TILT_CAPUZ, 3), cols, linhas)
        if chave not in self._cache_capuz:
            pontos, _info = obter_modelo_tilt(nome, TILT_CAPUZ)
            info = _info_ajuste_anim(nome, TILT_CAPUZ)
            cv, (s, cx, cy) = desenhar_pontos(pontos, cols, linhas, info, 0.0)
            quadro = _compactar(cv, _PALETAS_CAPUZ)
            olhos = []
            # retângulo do código dentro do buraco do olho (caveira do capuz)
            larg = max(6, int(s * 0.40 / 2.0))
            alt = max(2, int(s * 0.31 / 4.0))
            for sx in (-1, 1):
                px, py = _projetar(sx * 0.25, 0.07, 0.52, s, cx, cy, 0.0, TILT_CAPUZ)
                col0 = int(px) // 2 - larg // 2
                lin0 = int(py) // 4 - alt // 2
                col0 = max(0, min(max(0, cols - larg), col0))
                lin0 = max(0, min(max(0, linhas - alt), lin0))
                olhos.append((col0, lin0, larg, alt))
            self._cache_capuz[chave] = (quadro, olhos)
        return self._cache_capuz[chave]

    def _desenhar_codigo_olhos(self, grade, topo, off_x, olhos, agora, rindo=False):
        if rindo:
            passo = max(0, self._risada_passo)
            paleta = PALETA_CODIGO_RISADA
            for k, (col, lin, larg, alt) in enumerate(olhos):
                for j in range(alt):
                    _colar(grade, topo + lin + j, off_x + col, " " * larg, None)
                    idx = (passo * 3 + j * 5 + k * 4) % len(CODIGO_OLHO)
                    texto = CODIGO_OLHO[idx]
                    if j == alt - 1:
                        cursor = "█" if (passo % 2 == 0) else "▄"
                        texto = texto[: max(0, larg - 1)] + cursor
                    fg = paleta[(j * 2 + k + 1 + (passo % 2)) % len(paleta)]
                    _colar(grade, topo + lin + j, off_x + col, texto[:larg], fg)
            return
        passo = self._codigo_passo
        pulso = int(round(1.5 + 1.5 * math.sin(agora * 2.6)))
        for k, (col, lin, larg, alt) in enumerate(olhos):
            for j in range(alt):
                _colar(grade, topo + lin + j, off_x + col, " " * larg, None)
                idx = (passo + j * 3 + k * 7) % len(CODIGO_OLHO)
                texto = CODIGO_OLHO[idx]
                pos = int(2 + 5 * (j + 0.6) / alt) + (pulso if j == alt - 1 else 0)
                fg = PALETA_CODIGO[max(0, min(len(PALETA_CODIGO) - 1, pos))]
                if j == alt - 1:
                    cursor = "█" if (passo % 2 == 0) else "_"
                    texto = texto[: max(0, larg - 1)] + cursor
                _colar(grade, topo + lin + j, off_x + col, texto[:larg], fg)

    def _desenhar_aba_capuz(self, grade, larg, alt, agora):
        topo = 2
        alt_util = max(4, alt - 5)
        cols_util = max(24, larg - 4)
        nome = ABAS[self.aba][1]
        quadro, olhos = self._obter_capuz(nome, cols_util, alt_util)
        rindo = self._anim_modo == "risada" and self._anim is not None
        if rindo:
            frames = _ANIM_CACHE.get(_chave_anim(nome, cols_util, alt_util, TILT_CAPUZ, self._anim))
            if frames is not None:
                quadro = frames[max(0, min(len(frames) - 1, self._anim_quadro))]
        off_x = 2
        largura = min(cols_util, max(0, larg - off_x))
        _colar_frame(grade, topo, off_x, quadro, cols_util, alt_util, largura, alt - 2 - topo)
        self._desenhar_codigo_olhos(grade, topo, off_x, olhos, agora, rindo=rindo)

    def _desenhar_rodape(self, grade, larg, alt, agora=None):
        if agora is None:
            agora = time.monotonic()
        tema = _tema()
        if alt >= 2 and larg > 4:
            grade[alt - 2][1] = ("▌", tema["acento"], None)
            grade[alt - 1][1] = ("▌", tema["acento_profundo"], None)
        if self._aba_tem_menu():
            _ident, _secao, rotulo, dica = self.itens[self.selecao]
            texto = "› " + rotulo + (f" — {dica}" if dica else "")
            _colar(grade, alt - 2, 3, texto[: max(0, larg - 5)], 244)
            atalhos = [("↑↓", "navegar / girar 360°"), ("↵", "executar"),
                       ("←→", "abas"), ("t", "tema"), ("?", "ajuda"), ("q", "sair")]
        else:
            rodape = ABAS[self.aba][3]
            _colar(grade, alt - 2, 3, rodape[: max(0, larg - 5)], COR_DIM)
            atalhos = [("←→", "abas"), ("esc", "voltar"), ("t", "tema"),
                       ("?", "ajuda"), ("q", "sair")]
        x = 3
        for tecla, acao in atalhos:
            if x + len(tecla) + 1 + len(acao) >= larg - 1:
                break
            _colar(grade, alt - 1, x, tecla, tema["secao"])
            x += len(tecla) + 1
            _colar(grade, alt - 1, x, acao, COR_DIM)
            x += len(acao) + 3
        if agora - self._toast_t0 > 2.4 or not self._toast_texto:
            partes = []
            if self.som:
                partes.append("♪ som")
            else:
                partes.append("♪ mudo")
            if self.fundo != "nenhum":
                partes.append("✦ " + _nome_fundo(self.fundo).lower())
            partes.append(_tema()["nome"])
            status = " · ".join(partes)
            if x + len(status) + 1 < larg - 1:
                _colar(grade, alt - 1, larg - len(status) - 2, status, 238)

    def _desenhar_equalizer(self, grade, larg, alt, agora):
        if self._anim_modo != "risada" or self._anim is None or larg < 28 or alt < 4:
            return
        if self._toast_texto and agora - self._toast_t0 < 2.4:
            return
        tema = _tema()
        n = 7
        barras = "▁▂▃▄▅▆▇"
        paleta = (tema["acento_profundo"], tema["acento_escuro"], tema["acento"],
                  tema["secao"], tema["brilho"])
        x0 = max(4, larg - n - 6)
        _colar(grade, 1, x0 - 2, "♪ ", tema["acento"])
        for i in range(n):
            v = (math.sin(agora * 13.0 + i * 0.9) + math.sin(agora * 7.3 + i * 1.7) + 2.0) / 4.0
            v = max(0.0, min(0.999, v))
            ch = barras[int(v * len(barras))]
            _colar(grade, 1, x0 + i, ch, paleta[min(len(paleta) - 1, int(v * len(paleta)))])

    def _montar_grade(self, agora, larg, alt):
        grade = [[(" ", None, None) for _ in range(larg)] for _ in range(alt)]
        self._desenhar_topo(grade, larg, alt, agora)
        if self._aba_tem_menu():
            self._desenhar_aba_caveira(grade, larg, alt, agora)
        else:
            self._desenhar_aba_capuz(grade, larg, alt, agora)
        self._desenhar_brilho_fundo(grade, larg, alt, agora)
        self._desenhar_rodape(grade, larg, alt, agora)
        self._emitir_toast(grade, larg, alt, agora)
        self._desenhar_equalizer(grade, larg, alt, agora)
        self._desenhar_aura(grade, larg, alt, agora)
        self._aplicar_glitch(grade, larg, alt, agora)
        return grade

    def _frame(self, agora, larg, alt):
        return [_linha_ansi(linha) for linha in self._montar_grade(agora, larg, alt)]

    def _mostrar_grade(self, grade, limpar=False):
        linhas = [_linha_ansi(linha) for linha in grade]
        prefixo = "\x1b[2J" if limpar else ""
        self._saida.write(prefixo + "\x1b[H" + "\r\n".join(linhas) + "\x1b[0m")
        self._saida.flush()

    # ------------------------------- laço ----------------------------------

    def _loop(self):
        ultimo_tam = None
        limpar = False
        while True:
            agora = time.monotonic()
            larg, alt = self._dimensoes()
            if (larg, alt) != ultimo_tam:
                if ultimo_tam is not None:
                    # mudou o tamanho: cancela giro em andamento, limpa a tela
                    # e reenfileira os quadros pro novo tamanho
                    limpar = True
                    self.giro_ativo = False
                    _GIRO_EM_ANDAMENTO[0] = False
                    self.giro_quadro = 0
                    self._frames_pedidos = None
                    if self._aba_tem_menu():
                        self.giro_fila = max(self.giro_fila, 1)
                self._sujo = True
                self._ultimo_agora = agora
                self._frames_pedidos = None
            pedido = (self.aba, larg, alt)
            if pedido != self._frames_pedidos:
                self._solicitar_frames(larg, alt)
                self._frames_pedidos = pedido
                if self._anim_modo == "ocio":
                    self._anim_quadro = -1
            self._atualizar(agora, larg, alt)
            if self._aba_tem_menu():
                if self.giro_ativo:
                    periodo = 1.0 / FPS_GIRO
                    espera = max(0.0, periodo - (time.monotonic() - agora))
                else:
                    nome = ABAS[self.aba][1]
                    _, alt_util, skull_cols, _mc, _ml = self._layout_caveira(larg, alt)
                    prontas = (self._anim is not None and
                               _chave_anim(nome, skull_cols, alt_util, TILT_CAVEIRA, self._anim) in _ANIM_CACHE)
                    espera = 0.03 if prontas else 0.05
                redesenhar = self._sujo
            else:
                redesenhar = self._sujo
                if self._anim_modo == "risada":
                    espera = 0.025
                else:
                    proximo = self._codigo_t0 + (self._codigo_passo + 1) * CODIGO_INTERVALO
                    espera = max(0.0, min(0.25, proximo - agora))
            if redesenhar:
                grade = self._montar_grade(agora, larg, alt)
                self._mostrar_grade(grade, limpar)
                self._sujo = False
                limpar = False
                ultimo_tam = (larg, alt)
            for tecla in self._ler_teclas(espera):
                resposta = self._tratar(tecla, time.monotonic())
                if resposta is not None:
                    return resposta
                self._atualizar(time.monotonic(), larg, alt)

    def executar(self):
        self._saida = sys.stdout
        try:
            with _TerminalRaw():
                try:
                    return self._loop()
                except KeyboardInterrupt:
                    return 0
        finally:
            _GIRO_EM_ANDAMENTO[0] = False
            _ANIM_ATIVO[0] = None
            _parar_audio_risada()

    # ---------------------------- janelas cmd ------------------------------

    def _caixa_janela(self, larg, alt):
        if larg <= 1 or alt <= 1:
            return 0, 0, max(1, larg), max(1, alt)
        W = min(max(24, larg - 4), 78)
        W = max(10, min(W, larg - 1))
        H = min(max(8, alt - 2), 22)
        H = max(5, min(H, alt))
        x0 = max(0, (larg - W) // 2)
        y0 = max(0, (alt - H) // 2)
        return x0, y0, W, H

    def _pintar_moldura(self, grade, x0, y0, W, H, titulo, dica="", direita="ESC voltar",
                        sombra=True):
        # Desenha a janela estilo cmd com o tema atual: título em gradiente 3D
        # com um brilho que varre devagar, laterais com relevo (clara/escura),
        # sombra deslocada e rodapé com a dica de atalhos.
        if not grade or W < 4 or H < 3:
            return
        alt = len(grade)
        larg = len(grade[0])
        tema = _tema()
        AC, AE, AP, SEC, BR = (tema["acento"], tema["acento_escuro"], tema["acento_profundo"],
                               tema["secao"], tema["brilho"])
        estilo = MOLDURAS[self.moldura % len(MOLDURAS)]
        if sombra:
            for r in range(y0 + 1, min(alt, y0 + H + 1)):
                alvo = grade[r]
                for c in range(x0 + 1, min(larg, x0 + W + 1)):
                    if r >= y0 + H or c >= x0 + W:
                        alvo[c] = ("░", 237, None)
        # fundo preto opaco (esconde a TUI atrás da janela)
        for r in range(y0, min(alt, y0 + H)):
            if r < 0:
                continue
            alvo = grade[r]
            for c in range(max(0, x0), min(larg, x0 + W)):
                alvo[c] = (" ", None, None)

        def cor_faixa(i):
            fr = i / max(1, W - 1)
            if fr < 0.18:
                return AC
            if fr < 0.58:
                return AE
            return AP

        # brilho que passeia pela barra de título (só em janelas com largura boa)
        faixa = int(time.monotonic() * 16) % max(1, W)

        def cor_barra(i):
            if W >= 24 and (i - faixa) % max(1, W) in (0, 1):
                return SEC
            return cor_faixa(i)

        if 0 <= y0 < alt:
            linha = grade[y0]
            for i in range(W):
                if 0 <= x0 + i < larg:
                    linha[x0 + i] = (" ", None, cor_barra(i))
            prefixo = estilo["prefixo"]
            tit = prefixo + titulo.upper()
            dir_txt = (" " + direita + " ") if direita else ""
            espaco = W - len(dir_txt) - 2
            if len(tit) > espaco:
                tit = tit[: max(0, espaco - 1)] + "…" if espaco > 1 else ""
            for i, ch in enumerate(tit):
                if 1 + i < W and 0 <= x0 + 1 + i < larg:
                    linha[x0 + 1 + i] = (ch, BR, cor_barra(1 + i))
            if dir_txt:
                ini = W - len(dir_txt)
                for i, ch in enumerate(dir_txt):
                    if 0 <= ini + i < W and 0 <= x0 + ini + i < larg:
                        linha[x0 + ini + i] = (ch, 224, cor_barra(ini + i))
            if estilo["cse"] and 0 <= x0 < larg:
                linha[x0] = (estilo["cse"], BR, cor_faixa(0))
            if estilo["csd"] and 0 <= x0 + W - 1 < larg:
                linha[x0 + W - 1] = (estilo["csd"], AC, cor_faixa(W - 1))
        # bordas laterais (esquerda clara, direita escura = relevo 3D)
        for r in range(max(0, y0 + 1), min(alt, y0 + H - 1)):
            if 0 <= x0 < larg:
                grade[r][x0] = (estilo["ve"], AC, None)
            if 0 <= x0 + W - 1 < larg:
                grade[r][x0 + W - 1] = (estilo["vd"], AE, None)
        # borda de baixo com a dica de atalhos embutida
        yb = y0 + H - 1
        if 0 <= yb < alt:
            lb = grade[yb]
            for i in range(W):
                if 0 <= x0 + i < larg:
                    lb[x0 + i] = (estilo["h"], AE, None)
            if 0 <= x0 < larg:
                lb[x0] = (estilo["cie"], AE, None)
            if 0 <= x0 + W - 1 < larg:
                lb[x0 + W - 1] = (estilo["cid"], AE, None)
            if dica:
                txt = " " + dica + " "
                max_t = max(0, W - 4)
                if len(txt) > max_t:
                    txt = txt[: max(0, max_t - 1)] + "…" if max_t > 0 else ""
                for i, ch in enumerate(txt):
                    if 0 <= x0 + 2 + i < larg and x0 + 2 + i < x0 + W - 1:
                        lb[x0 + 2 + i] = (ch, 224, None)

    def _moldura_janela(self, grade, larg, alt, titulo, dica="", direita="ESC voltar"):
        x0, y0, W, H = self._caixa_janela(larg, alt)
        self._pintar_moldura(grade, x0, y0, W, H, titulo, dica, direita)
        return x0, y0, W, H

    def _abrir_pop(self, titulo):
        # efeito 3D de abertura: a janela "salta" crescendo em 3 quadros
        self._em_modal = True
        for fr in (0.42, 0.68, 0.88):
            agora = time.monotonic()
            larg, alt = self._dimensoes()
            grade = self._montar_grade(agora, larg, alt)
            x0, y0, W, H = self._caixa_janela(larg, alt)
            w = max(8, min(larg, int(W * fr)))
            h = max(3, min(alt, int(H * fr)))
            xx = max(0, min(larg - w, x0 + (W - w) // 2))
            yy = max(0, min(alt - h, y0 + (H - h) // 2))
            self._pintar_moldura(grade, xx, yy, w, h, titulo, "", "")
            self._mostrar_grade(grade)
            time.sleep(0.022)

    def _campo_linha(self, grade, y, x_ini, largura, valor, cursor, foco, pisca):
        # Linha de campo de texto com barra/realce e cursor piscando.
        if not (0 <= y < len(grade)) or largura <= 2:
            return
        tema = _tema()
        alvo = grade[y]
        x_ini = max(0, x_ini)
        fim = min(len(alvo), x_ini + largura)
        if x_ini >= fim:
            return
        bg = 236 if foco else 234
        for c in range(x_ini, fim):
            alvo[c] = (" ", None, bg)
        alvo[x_ini] = ("▐" if foco else " ", tema["acento"] if foco else 238, bg)
        if fim - 1 > x_ini:
            alvo[fim - 1] = ("▐" if foco else " ", tema["acento_profundo"] if foco else 238, bg)
        area = max(0, (fim - 1) - (x_ini + 2))
        if area <= 0:
            return
        ini_txt = 0
        if cursor >= area:
            ini_txt = cursor - area + 1
        vis = valor[ini_txt: ini_txt + area]
        fg = 231 if foco else 247
        for i, ch in enumerate(vis):
            col = x_ini + 2 + i
            if col >= fim - 1:
                break
            alvo[col] = (ch, fg, bg)
        if foco:
            col_cursor = x_ini + 2 + (cursor - ini_txt)
            if col_cursor < fim - 1:
                if pisca:
                    if cursor < len(valor):
                        alvo[col_cursor] = (valor[cursor], 231, tema["acento"])
                    else:
                        alvo[col_cursor] = ("█", tema["acento"], bg)

    def _janela_menu(self, titulo, subtitulo, itens, linhas_extra=None, dica=None,
                     pop=True, sel_inicial=0):
        itens = list(itens)
        if not itens:
            return None
        sel = max(0, min(int(sel_inicial), len(itens) - 1))
        scroll = 0
        dica = dica or "↑↓ escolher · Enter confirmar · Esc voltar"
        if pop:
            self._abrir_pop(titulo)
        antes_modal = self._em_modal
        self._em_modal = True
        while True:
            agora = time.monotonic()
            larg, alt = self._dimensoes()
            grade = self._montar_grade(agora, larg, alt)
            tema = _tema()
            x0, y0, W, H = self._moldura_janela(grade, larg, alt, titulo, dica, "ESC voltar")
            cx0, cw, cy0, ch = x0 + 2, max(1, W - 4), y0 + 1, max(1, H - 2)
            y = cy0
            if subtitulo:
                _colar(grade, y, cx0, "› ", tema["secao"])
                _colar(grade, y, cx0 + 2, subtitulo[: max(0, cw - 2)], 244)
            y += 1
            if linhas_extra:
                for ln in linhas_extra:
                    for pedaco in _quebrar_linhas(ln, cw - 1):
                        if y >= cy0 + ch:
                            break
                        _colar(grade, y, cx0 + 1, pedaco, _cor_linha(pedaco) if pedaco.strip() else 252)
                        y += 1
                if y < cy0 + ch:
                    y += 1
            total = len(itens)
            vis = max(1, cy0 + ch - y)
            sel = max(0, min(sel, total - 1))
            if sel < scroll:
                scroll = sel
            elif sel >= scroll + vis:
                scroll = sel - vis + 1
            scroll = max(0, min(scroll, max(0, total - vis)))
            for k in range(vis):
                i = scroll + k
                if i >= total:
                    break
                _chave, rotulo, dica_item = itens[i]
                yy = y + k
                if i == sel:
                    partes = [(rotulo, COR_BRANCO)]
                    if dica_item:
                        partes.append(("  " + dica_item, 224))
                    _barra_selecao(grade, yy, cx0, cw, partes, recuo=2)
                else:
                    _colar(grade, yy, cx0 + 2, rotulo[: max(0, cw - 2)], 252)
                    if dica_item:
                        col = cx0 + 2 + len(rotulo) + 2
                        if col + len(dica_item) <= cx0 + cw:
                            _colar(grade, yy, col, dica_item, 238)
            if total > vis:
                ind = f"{sel + 1}/{total}"
                _colar(grade, cy0, x0 + W - 3 - len(ind), ind, 224)
            self._mostrar_grade(grade)
            teclas = self._ler_teclas(0.2)
            if not teclas:
                continue
            for t in teclas:
                if t == "sair":
                    self._em_modal = antes_modal
                    return "sair"
                if t in ("esc", "q", "Q"):
                    self._em_modal = antes_modal
                    return None
                if t in ("cima", "k", "K"):
                    sel = (sel - 1) % total
                elif t in ("baixo", "j", "J"):
                    sel = (sel + 1) % total
                elif t == "home":
                    sel = 0
                elif t == "end":
                    sel = total - 1
                elif t == "pgup":
                    sel = max(0, sel - 5)
                elif t == "pgdown":
                    sel = min(total - 1, sel + 5)
                elif t == "enter":
                    self._em_modal = antes_modal
                    return itens[sel][0]

    def _janela_confirmar(self, titulo, linhas, sim="Sim, continuar", nao="Não, cancelar"):
        return self._janela_menu(
            titulo, "Confirme antes de continuar",
            [("sim", sim, ""), ("nao", nao, "")],
            linhas_extra=linhas,
            dica="↑↓ escolher · Enter confirmar · Esc cancelar",
        )

    def _janela_form(self, titulo, subtitulo, campos, botao="Confirmar", validar=None, dica=None):
        # campos: [(rótulo, valor inicial, dica, "texto"|"int")]
        valores = [str(c[1]) for c in campos]
        cursores = [len(v) for v in valores]
        ativo = 0
        erro = ""
        idx_botao = len(campos)
        dica = dica or "Tab/↑↓ campos · Enter confirmar · Esc cancelar"
        self._abrir_pop(titulo)
        antes_modal = self._em_modal
        self._em_modal = True
        while True:
            agora = time.monotonic()
            larg, alt = self._dimensoes()
            grade = self._montar_grade(agora, larg, alt)
            tema = _tema()
            x0, y0, W, H = self._moldura_janela(grade, larg, alt, titulo, dica, "ESC cancelar")
            cx0, cw, cy0, ch = x0 + 2, max(1, W - 4), y0 + 1, max(1, H - 2)
            if subtitulo:
                _colar(grade, cy0, cx0, "› ", tema["secao"])
                _colar(grade, cy0, cx0 + 2, subtitulo[: max(0, cw - 2)], 244)
            y_top = cy0 + 1
            yb = cy0 + ch - 1 - (1 if erro else 0)
            if yb < y_top:
                yb = y_top
            vis = max(1, (yb - y_top) // 2)
            ini = 0
            if ativo < len(campos):
                if ativo >= vis:
                    ini = ativo - vis + 1
            ini = max(0, min(ini, max(0, len(campos) - vis)))
            for pos in range(vis):
                i = ini + pos
                if i >= len(campos):
                    break
                rotulo_c, _ini_c, dica_c, _modo_c = campos[i]
                foc = (i == ativo)
                yy = y_top + pos * 2
                _colar(grade, yy, cx0, "› " if foc else "  ", tema["acento"] if foc else 238)
                _colar(grade, yy, cx0 + 2, rotulo_c[: max(0, cw - 2)], COR_BRANCO if foc else 244)
                if dica_c:
                    col = cx0 + 2 + len(rotulo_c) + 2
                    if col + 4 < cx0 + cw:
                        _colar(grade, yy, col, dica_c[: max(0, cx0 + cw - col)], 238)
                self._campo_linha(grade, yy + 1, cx0, cw, valores[i], cursores[i], foc,
                                  int(agora * 2.5) % 2 == 0)
            if len(campos) > vis:
                ind = f"{ini + 1}-{min(len(campos), ini + vis)}/{len(campos)}"
                _colar(grade, cy0, x0 + W - 3 - len(ind), ind, 224)
            if ativo == idx_botao:
                _barra_selecao(grade, yb, cx0, cw, [("↵ " + botao, COR_BRANCO)], recuo=2)
            else:
                _colar(grade, yb, cx0 + 2, "[ " + botao + " ]", 244)
            if erro:
                _colar(grade, yb + 1, cx0 + 1, ("✘ " + erro)[: max(0, cw - 1)], 196)
            self._mostrar_grade(grade)
            teclas = self._ler_teclas(0.12)
            if not teclas:
                continue
            for t in teclas:
                if t == "sair":
                    self._em_modal = antes_modal
                    return "sair"
                if t == "esc":
                    self._em_modal = antes_modal
                    return None
                if ativo < len(campos):
                    modo_c = campos[ativo][3]
                    if t == "enter":
                        ativo += 1
                        erro = ""
                    elif t in ("tab", "baixo"):
                        ativo = (ativo + 1) % (len(campos) + 1)
                        erro = ""
                    elif t in ("shift_tab", "cima"):
                        ativo = (ativo - 1) % (len(campos) + 1)
                        erro = ""
                    elif t == "esquerda":
                        cursores[ativo] = max(0, cursores[ativo] - 1)
                    elif t == "direita":
                        cursores[ativo] = min(len(valores[ativo]), cursores[ativo] + 1)
                    elif t == "home":
                        cursores[ativo] = 0
                    elif t == "end":
                        cursores[ativo] = len(valores[ativo])
                    elif t == "backspace":
                        c = cursores[ativo]
                        if c > 0:
                            valores[ativo] = valores[ativo][: c - 1] + valores[ativo][c:]
                            cursores[ativo] = c - 1
                            erro = ""
                    elif t == "delete":
                        c = cursores[ativo]
                        if c < len(valores[ativo]):
                            valores[ativo] = valores[ativo][:c] + valores[ativo][c + 1:]
                            erro = ""
                    elif isinstance(t, str) and len(t) == 1 and ord(t) >= 32:
                        if modo_c == "int" and not t.isdigit():
                            continue
                        if len(valores[ativo]) >= 300:
                            continue
                        c = cursores[ativo]
                        valores[ativo] = valores[ativo][:c] + t + valores[ativo][c:]
                        cursores[ativo] = c + 1
                        erro = ""
                else:
                    if t == "enter":
                        msg = validar(valores) if validar else None
                        if msg:
                            erro = msg
                        else:
                            self._em_modal = antes_modal
                            return [v.strip() for v in valores]
                    elif t in ("tab", "baixo"):
                        ativo = 0
                    elif t in ("shift_tab", "cima"):
                        ativo = max(0, len(campos) - 1)

    def _janela_resultado(self, titulo, texto, ok=True, subtitulo="", cabecalho=None):
        texto = _limpar_saida_tui(texto)
        scroll = 0
        largura_cache = -1
        linhas = []
        antes_modal = self._em_modal
        self._em_modal = True
        while True:
            agora = time.monotonic()
            larg, alt = self._dimensoes()
            grade = self._montar_grade(agora, larg, alt)
            x0, y0, W, H = self._moldura_janela(
                grade, larg, alt, titulo, "↑↓/PgUp/PgDn rolar · Enter/Esc fechar", "ESC fechar")
            cx0, cw, cy0, ch = x0 + 2, max(1, W - 4), y0 + 1, max(1, H - 2)
            if cw != largura_cache:
                largura_cache = cw
                linhas = _quebrar_linhas(texto or "(sem saída)", cw - 1)
            if cabecalho:
                cab = cabecalho
                cor_cab = _tema()["secao"]
            else:
                cab = "✔ Concluído" if ok else "✘ Não deu certo"
                cor_cab = COR_VERDE if ok else COR_VERMELHO
            _colar(grade, cy0, cx0, cab, cor_cab)
            if subtitulo:
                col_s = cx0 + len(cab) + 2
                _colar(grade, cy0, col_s, subtitulo[: max(0, cx0 + cw - col_s)], COR_DIM)
            if cy0 + 1 < cy0 + ch:
                _colar(grade, cy0 + 1, cx0, "─" * max(0, cw - 1), COR_LINHA)
            area = max(1, ch - 2)
            total = len(linhas)
            scroll = max(0, min(scroll, max(0, total - area)))
            for j in range(area):
                i = scroll + j
                if i >= total:
                    break
                ln = linhas[i]
                fg = _cor_linha(ln) if ln.strip() else COR_TEXTO
                _colar(grade, cy0 + 2 + j, cx0 + 1, ln[: max(0, cw - 1)], fg)
            if total > area:
                ind = f"{scroll + 1}-{min(total, scroll + area)}/{total}"
                _colar(grade, cy0, x0 + W - 3 - len(ind), ind, 224)
                _desenhar_scrollbar(grade, x0 + W - 2, cy0 + 2, area, total, area, scroll)
            self._mostrar_grade(grade)
            for t in self._ler_teclas(0.1):
                if t == "sair":
                    self._em_modal = antes_modal
                    return "sair"
                if t in ("esc", "enter", "q", "Q"):
                    self._em_modal = antes_modal
                    return None
                if t in ("cima", "k", "K"):
                    scroll = max(0, scroll - 1)
                elif t in ("baixo", "j", "J"):
                    scroll = min(max(0, total - area), scroll + 1)
                elif t == "pgup":
                    scroll = max(0, scroll - area)
                elif t == "pgdown":
                    scroll = min(max(0, total - area), scroll + area)
                elif t == "home":
                    scroll = 0
                elif t == "end":
                    scroll = max(0, total - area)

    def _janela_executar(self, titulo, subtitulo, funcao, com_evento=False):
        # Roda a ação numa thread (sem travar a tela), captura a saída e mostra
        # o resultado dentro de outra janela. Devolve ("sair", None) se Ctrl+C,
        # (None, None) se cancelou no Esc, ou (ok, valor_de_retorno).
        evento = threading.Event()
        caixa = {}
        buffer_saida = io.StringIO()

        def alvo():
            try:
                with contextlib.redirect_stdout(buffer_saida), contextlib.redirect_stderr(buffer_saida):
                    if com_evento:
                        valor = funcao(evento)
                    else:
                        valor = funcao()
                caixa["valor"] = valor
                caixa["traceback"] = None
            except BaseException as exc:
                caixa["traceback"] = traceback.format_exception_only(type(exc), exc)
                if not isinstance(exc, Exception):
                    caixa["traceback"] = ["".join(traceback.format_exception(type(exc), exc, exc.__traceback__))]
            finally:
                caixa["fim"] = True

        th = threading.Thread(target=alvo, daemon=True, name="acao-tui")
        t0 = time.monotonic()
        self._abrir_pop(titulo)
        th.start()
        girando = "▖▘▝▗"
        while not caixa.get("fim"):
            if time.monotonic() - t0 > 3600:
                evento.set()
                break
            agora = time.monotonic()
            larg, alt = self._dimensoes()
            grade = self._montar_grade(agora, larg, alt)
            tema = _tema()
            x0, y0, W, H = self._moldura_janela(grade, larg, alt, titulo, "ESC cancelar", "ESC cancelar")
            cx0, cw, cy0, ch = x0 + 2, max(1, W - 4), y0 + 1, max(1, H - 2)
            if subtitulo:
                _colar(grade, cy0, cx0, "› ", tema["secao"])
                _colar(grade, cy0, cx0 + 2, subtitulo[: max(0, cw - 2)], 244)
            sp = girando[int(agora * 10) % len(girando)]
            linha_sp = f"{sp} {subtitulo or 'Trabalhando'}..."
            _colar(grade, cy0 + 2, cx0 + 1, linha_sp[: max(0, cw - 2)], tema["secao"])
            decorrido = agora - t0
            _colar(grade, cy0 + 3, cx0 + 1, f"tempo: {decorrido:.1f}s", COR_DIM)
            if subtitulo:
                _colar(grade, cy0 + 4, cx0 + 1, "aguarde um instante (pode demorar)...", COR_DIM)
            try:
                parcial = _limpar_saida_tui(buffer_saida.getvalue())
            except Exception:
                parcial = ""
            ultimas = [l for l in parcial.split("\n") if l.strip()][-3:]
            for j, ln in enumerate(ultimas):
                yy = cy0 + 6 + j
                if yy < cy0 + ch:
                    _colar(grade, yy, cx0 + 1, ln[: max(0, cw - 2)], COR_SUAVE)
            self._mostrar_grade(grade)
            for t in self._ler_teclas(0.04):
                if t == "sair":
                    evento.set()
                    return "sair", None
                if t == "esc":
                    evento.set()
                    return None, None
        if caixa.get("traceback"):
            saida = _limpar_saida_tui(buffer_saida.getvalue())
            texto = (saida + "\n" if saida.strip() else "") + "".join(caixa["traceback"])
            resultado = self._janela_resultado(titulo, texto, ok=False, subtitulo=subtitulo)
            if resultado == "sair":
                return "sair", None
            return False, None
        saida = _limpar_saida_tui(buffer_saida.getvalue())
        valor = caixa.get("valor")
        falhou = valor is False or valor is None
        if not falhou:
            for ln in saida.split("\n"):
                if ln.lstrip().startswith("✘"):
                    falhou = True
                    break
        if evento.is_set() or caixa.get("cancelado"):
            return None, None
        ok_ = not falhou
        if not saida.strip():
            if isinstance(valor, (str, Path)):
                texto = str(valor)
            elif valor in (None, True, False):
                texto = "(sem saída)"
            else:
                texto = str(valor)
        else:
            texto = saida.rstrip()
        resultado = self._janela_resultado(titulo, texto, ok=ok_, subtitulo=subtitulo)
        if resultado == "sair":
            return "sair", None
        return ok_, valor

    def _janela_shell(self):
        historico = []
        hist_idx = 0
        texto = ""
        cursor = 0
        log = []
        scroll = 0
        estado = {"proc": None, "saida": None}
        girando = "▖▘▝▗"
        dica = "Enter executa · ↑↓ histórico · PgUp/PgDn rolam · 'sair' fecha"
        self._abrir_pop("Shell do celular")
        while True:
            # coleta o resultado do comando que estava rodando
            if (estado["proc"] is not None and not estado["proc"].is_alive()
                    and estado["saida"] is not None):
                saida_cmd = _limpar_saida_tui("\n".join(estado["saida"]))
                for ln in saida_cmd.split("\n"):
                    log.append((ln, _cor_linha(ln) if ln.strip() else COR_TEXTO))
                estado["proc"] = None
                estado["saida"] = None
                self._sujo = True
            agora = time.monotonic()
            larg, alt = self._dimensoes()
            grade = self._montar_grade(agora, larg, alt)
            tema = _tema()
            x0, y0, W, H = self._moldura_janela(grade, larg, alt, "Shell do celular", dica, "ESC fechar")
            cx0, cw, cy0, ch = x0 + 2, max(1, W - 4), y0 + 1, max(1, H - 2)
            _colar(grade, cy0, cx0, "› ", tema["secao"])
            _colar(grade, cy0, cx0 + 2, f"{self.info.marca} {self.info.modelo} · {self.serial}"[: max(0, cw - 2)], 244)
            # área do log (até 2 linhas acima do prompt)
            area_log = max(1, ch - 4)
            largas = []
            for ln, fg in log:
                for pedaco in _quebrar_linhas(ln, cw - 2):
                    largas.append((pedaco, fg if pedaco.strip() else COR_TEXTO))
            if estado["proc"] is not None:
                sp = girando[int(agora * 10) % len(girando)]
                largas.append((f"{sp} executando...", 224))
            total = len(largas)
            scroll = max(0, min(scroll, max(0, total - area_log)))
            ini = max(0, total - area_log - scroll)
            y_log = cy0 + 2
            for j in range(area_log):
                i = ini + j
                if i >= total:
                    break
                pedaco, fg = largas[i]
                _colar(grade, y_log + j, cx0 + 1, pedaco[: max(0, cw - 2)], fg)
            if total > area_log:
                _desenhar_scrollbar(grade, x0 + W - 2, y_log, area_log, total, area_log, ini)
            y_sep = cy0 + ch - 2
            y_prompt = cy0 + ch - 1
            if y_sep > y_log + area_log - 1:
                _colar(grade, y_sep, cx0, "─" * max(0, cw - 1), COR_LINHA)
            rotulo = "celular> "
            _colar(grade, y_prompt, cx0, rotulo, tema["secao"])
            area_txt = max(1, cw - 1 - len(rotulo))
            ini_txt = 0
            if cursor >= area_txt:
                ini_txt = cursor - area_txt + 1
            vis = texto[ini_txt: ini_txt + area_txt]
            for i, ch_t in enumerate(vis):
                col = cx0 + len(rotulo) + i
                if col >= cx0 + cw - 1:
                    break
                grade[y_prompt][col] = (ch_t, COR_BRANCO, None)
            col_cursor = cx0 + len(rotulo) + (cursor - ini_txt)
            if col_cursor < cx0 + cw - 1 and int(agora * 2.5) % 2 == 0:
                if cursor < len(texto):
                    grade[y_prompt][col_cursor] = (texto[cursor], 16, tema["acento"])
                else:
                    grade[y_prompt][col_cursor] = ("█", tema["acento"], None)
            self._mostrar_grade(grade)
            teclas = self._ler_teclas(0.05 if estado["proc"] is not None else 0.12)
            for t in teclas:
                if t == "sair":
                    return "sair"
                if t == "esc":
                    return None
                if t == "pgup":
                    scroll += 8
                    continue
                if t == "pgdown":
                    scroll = max(0, scroll - 8)
                    continue
                if t == "cima":
                    if historico and hist_idx > 0:
                        hist_idx -= 1
                        texto = historico[hist_idx]
                        cursor = len(texto)
                        scroll = 0
                    continue
                if t == "baixo":
                    if hist_idx < len(historico) - 1:
                        hist_idx += 1
                        texto = historico[hist_idx]
                    else:
                        hist_idx = len(historico)
                        texto = ""
                    cursor = len(texto)
                    continue
                if t == "enter":
                    if estado["proc"] is not None:
                        continue
                    comando = texto.strip()
                    if not comando:
                        continue
                    if comando.lower() in ("sair", "exit", "voltar"):
                        return None
                    historico.append(comando)
                    hist_idx = len(historico)
                    texto = ""
                    cursor = 0
                    scroll = 0
                    log.append(("celular> " + comando, 224))
                    saida_local = []

                    def rodar(cmd=comando, alvo=saida_local):
                        try:
                            r = self.adb.shell(cmd, self.serial, timeout=60)
                            partes = []
                            if r.saida:
                                partes.append(r.saida.rstrip("\n"))
                            if r.erro.strip():
                                partes.append(r.erro.rstrip("\n"))
                            if not r.ok and not r.saida.strip() and not r.erro.strip():
                                partes.append(erro(f"O comando falhou (código {r.codigo})."))
                            alvo.append("\n".join(partes) if partes else "  (sem saída)")
                        except BaseException as exc:
                            alvo.append(erro(f"Erro ao executar: {exc}"))

                    estado["saida"] = saida_local
                    estado["proc"] = th = threading.Thread(target=rodar, daemon=True, name="shell-tui")
                    th.start()
                    continue
                if estado["proc"] is not None:
                    continue
                if t == "esquerda":
                    cursor = max(0, cursor - 1)
                elif t == "direita":
                    cursor = min(len(texto), cursor + 1)
                elif t == "home":
                    cursor = 0
                elif t == "end":
                    cursor = len(texto)
                elif t == "backspace":
                    if cursor > 0:
                        texto = texto[: cursor - 1] + texto[cursor:]
                        cursor -= 1
                elif t == "delete":
                    texto = texto[:cursor] + texto[cursor + 1:]
                elif isinstance(t, str) and len(t) == 1 and ord(t) >= 32:
                    if len(texto) < 400:
                        texto = texto[:cursor] + t + texto[cursor:]
                        cursor += 1

    # --------------------------- ações das janelas -------------------------

    def _resultado_ou_fim(self, estado):
        # True se a ação pediu pra sair da TUI (Ctrl+C dentro de uma janela).
        return estado == "sair"

    def _sub_1(self):
        def acao():
            nova = obter_info(self.adb, self.serial)
            imprimir_info(nova)
            print()
            print(ok("Painel atualizado."))
            return nova
        estado, valor = self._janela_executar(
            "Painel do aparelho", "Lendo as informações do celular...", acao)
        if self._resultado_ou_fim(estado):
            return "sair"
        if isinstance(valor, InfoCelular):
            self.info = valor
        return None

    def _abrir_opcao(self, escolha):
        inicio = time.monotonic()
        self.giro_ativo = False
        self.giro_fila = 0
        _GIRO_EM_ANDAMENTO[0] = False
        self._flash = True
        self._disparar_glitch(1)
        self._sujo = True
        try:
            agora = time.monotonic()
            larg, alt = self._dimensoes()
            self._mostrar_grade(self._montar_grade(agora, larg, alt))
        except Exception:
            pass
        time.sleep(0.07)
        self._flash = False
        _parar_audio_risada()
        resposta = None
        try:
            self._em_modal = True
            metodo = getattr(self, f"_sub_{int(escolha)}", None)
            if metodo is not None:
                resposta = metodo()
        finally:
            self._em_modal = False
            self._deslocar_tempos(time.monotonic() - inicio)
            self._sujo = True
            self._codigo_passo = -1
            self._anim_quadro = -1
            self._flash = False
        return resposta

    # -------------------- visual & animações (23 a 27) --------------------

    def _sub_23(self):
        sel = 0
        primeira = True
        while True:
            itens = [
                ("tema", f"Tema: {_tema()['nome']} ({_tema()['desc']})", "Enter troca"),
                ("fundo", f"Fundo: {_nome_fundo(self.fundo)}", "brasas, matrix, estrelas, nenhum"),
                ("intensidade", f"Efeitos: {self.intensidade}", "leve, normal ou turbo"),
                ("moldura", f"Moldura: {MOLDURAS[self.moldura]['nome']}", "estilo das janelas"),
                ("scanlines", f"Scanlines: {'ligadas' if self.scanlines else 'desligadas'}",
                 "listras de TV antiga"),
                ("hud", f"HUD no topo: {'ligado' if self.hud else 'desligado'}",
                 "bateria, hora e modelo"),
                ("aura", f"Aura 3D na risada: {'ligada' if self.aura else 'desligada'}",
                 "faíscas em volta da caveira"),
                ("glitch", f"Glitch: {'ligado' if self.glitch else 'desligado'}",
                 "tremida quando muda algo"),
                ("som", f"Som da risada: {'ligado' if self.som else 'desligado'}",
                 "áudio junto com a risada"),
                ("risada", f"Risada automática: {self._rotulo_risada()}",
                 "12s, 20s, 30s ou desligada"),
                ("voltar", "Voltar", ""),
            ]
            escolha = self._janela_menu(
                "Personalizar interface", "tudo aplica na hora e fica salvo",
                itens, dica="↑↓ escolher · Enter alternar · Esc voltar",
                pop=primeira, sel_inicial=sel)
            primeira = False
            if escolha == "sair":
                return "sair"
            if escolha is None or escolha == "voltar":
                break
            if escolha == "tema":
                self._proximo_tema()
            elif escolha == "fundo":
                self._ciclar_fundo()
            elif escolha == "intensidade":
                self._ciclar_intensidade()
            elif escolha == "moldura":
                self._ciclar_moldura()
            elif escolha == "scanlines":
                self._alternar_scanlines()
            elif escolha == "hud":
                self._alternar_hud()
            elif escolha == "aura":
                self._alternar_aura()
            elif escolha == "glitch":
                self._alternar_glitch()
            elif escolha == "som":
                self._alternar_som()
            elif escolha == "risada":
                self._ciclar_intervalo_risada()
            sel = next((i for i, it in enumerate(itens) if it[0] == escolha), 0)
        return None

    def _sub_24(self):
        itens = [(str(i), tema["nome"], tema["desc"]) for i, tema in enumerate(TEMAS_UI)]
        escolha = self._janela_menu(
            "Temas & cores", f"tema atual: {_tema()['nome']} — {_tema()['desc']}",
            itens, dica="↑↓ escolher · Enter aplicar · Esc voltar",
            sel_inicial=self.tema)
        if escolha == "sair":
            return "sair"
        if escolha is None:
            return None
        indice = int(escolha)
        if indice == self.tema:
            self._toast("✦ Já está no tema " + _tema()["nome"])
            self._sujo = True
        else:
            self._definir_tema(indice)
        return None

    def _sub_25(self):
        sel = 0
        primeira = True
        while True:
            itens = [
                ("fundo", f"Efeito de fundo: {_nome_fundo(self.fundo)}", "Enter troca"),
                ("intensidade", f"Intensidade: {self.intensidade}", "leve, normal ou turbo"),
                ("scanlines", f"Scanlines: {'ligadas' if self.scanlines else 'desligadas'}",
                 "listras de TV antiga"),
                ("aura", f"Aura 3D na risada: {'ligada' if self.aura else 'desligada'}",
                 "faíscas girando em volta da caveira"),
                ("glitch", f"Glitch: {'ligado' if self.glitch else 'desligado'}",
                 "ruído quando muda algo"),
                ("hud", f"HUD no topo: {'ligado' if self.hud else 'desligado'}",
                 "bateria, hora e modelo"),
                ("voltar", "Voltar", ""),
            ]
            escolha = self._janela_menu(
                "Efeitos de fundo & 3D", "deixe a tela viva sem pesar",
                itens, dica="↑↓ escolher · Enter alternar · Esc voltar",
                pop=primeira, sel_inicial=sel)
            primeira = False
            if escolha == "sair":
                return "sair"
            if escolha is None or escolha == "voltar":
                break
            if escolha == "fundo":
                self._ciclar_fundo()
            elif escolha == "intensidade":
                self._ciclar_intensidade()
            elif escolha == "scanlines":
                self._alternar_scanlines()
            elif escolha == "aura":
                self._alternar_aura()
            elif escolha == "glitch":
                self._alternar_glitch()
            elif escolha == "hud":
                self._alternar_hud()
            sel = next((i for i, it in enumerate(itens) if it[0] == escolha), 0)
        return None

    def _sub_26(self):
        capuz = not self._aba_tem_menu()
        dica_capuz = "só nas abas 01 e 02" if capuz else ""
        itens = [
            ("risada", "Rir agora (clássica)", "risada + áudio"),
            ("gargalhada", "Gargalhada", "risada longa e alta"),
            ("risada_malvada", "Risada malvada", "começa baixinho e cresce"),
            ("risada_psico", "Risada de psicopata", "tremedeira e queixo rápido"),
            ("girar", "Giro 360° em 3D", dica_capuz or "a caveira gira inteira"),
            ("dancar", "Dançar", dica_capuz or "gingado no compasso"),
            ("sono", "Sono / cabeceando", dica_capuz or "a cabeça vai tombando"),
            ("voltar", "Voltar", ""),
        ]
        escolha = self._janela_menu(
            "Animações & 3D", "escolha uma pra ver a caveira mandar ver",
            itens, dica="↑↓ escolher · Enter assistir · Esc voltar")
        if escolha == "sair":
            return "sair"
        if escolha is None or escolha == "voltar":
            return None
        self._tocar_animacao(escolha)
        return None

    def _sub_27(self):
        itens = [(str(i), m["nome"], m["desc"]) for i, m in enumerate(MOLDURAS)]
        escolha = self._janela_menu(
            "Moldura das janelas", f"atual: {MOLDURAS[self.moldura % len(MOLDURAS)]['nome']}",
            itens, dica="↑↓ escolher · Enter aplicar · Esc voltar",
            sel_inicial=self.moldura % len(MOLDURAS))
        if escolha == "sair":
            return "sair"
        if escolha is None:
            return None
        indice = int(escolha)
        if indice != self.moldura:
            self.moldura = indice % len(MOLDURAS)
            self._salvar_ui()
            self._disparar_glitch(1)
            self._toast("▣ Moldura: " + MOLDURAS[self.moldura]["nome"])
            self._sujo = True
        return None

    def _sub_2(self):
        itens = [(pacote, nome, "") for _chave, (pacote, nome) in APPS.items()]
        itens.append(("@outro", "Outro aplicativo (nome ou pacote)", "ex.: com.spotify.music"))
        escolha = self._janela_menu(
            "Abrir aplicativo", "Qual aplicativo você quer abrir no celular?", itens,
            dica="↑↓ escolher · Enter abrir · Esc voltar")
        if escolha is None:
            return None
        if escolha == "sair":
            return "sair"
        nome = ""
        pacote = escolha
        for p, n, _d in itens:
            if p == escolha:
                nome = n
                break
        if escolha == "@outro":
            def validar_app(vs):
                if not resolver_app(vs[0]):
                    return "Não conheço esse app. Tente o pacote Android, ex.: com.spotify.music"
                return None
            valores = self._janela_form(
                "Abrir aplicativo", "Nome, apelido ou pacote do app",
                [("Aplicativo", "", "ex.: whatsapp, insta, com.spotify.music", "texto")],
                botao="Abrir", validar=validar_app)
            if valores is None:
                return None
            if valores == "sair":
                return "sair"
            escolhido = resolver_app(valores[0])
            pacote, nome = escolhido
        estado, _valor = self._janela_executar(
            "Abrir aplicativo", f"Abrindo {nome}...",
            lambda: abrir_app(self.adb, self.serial, pacote))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_3(self):
        def validar_num(vs):
            numero = re.sub(r"\D", "", vs[0] or "")
            if len(numero) < 8:
                return "Número inválido. Use DDI + DDD + número (mín. 8 dígitos)."
            return None
        valores = self._janela_form(
            "Conversa no WhatsApp", "Abre a conversa direto no celular",
            [("Número (DDI + DDD)", "", "ex.: 5511999999999", "texto"),
             ("Mensagem (opcional)", "", "já vai escrita na caixa de texto", "texto")],
            botao="Abrir conversa", validar=validar_num)
        if valores is None:
            return None
        if valores == "sair":
            return "sair"
        numero, mensagem = valores
        estado, _valor = self._janela_executar(
            "Conversa no WhatsApp", "Abrindo o WhatsApp no celular...",
            lambda: abrir_conversa_whatsapp(self.adb, self.serial, numero, mensagem or None))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_4(self):
        escolha = self._janela_menu(
            "Listar aplicativos", "Quais aplicativos você quer ver?",
            [("usuario", "Apps instalados pelo usuário", "sem os do sistema"),
             ("sistema", "Todos (incluindo os do sistema)", "lista maior")])
        if escolha is None:
            return None
        if escolha == "sair":
            return "sair"
        todos = escolha == "sistema"

        def acao():
            pacotes = listar_apps(self.adb, self.serial, todos=todos)
            if not pacotes:
                print(erro("Nenhum aplicativo encontrado."))
                return None
            rotulo = "Apps do sistema" if todos else "Apps instalados pelo usuário"
            print(f"── {rotulo} ──")
            for p in pacotes:
                print("  " + p)
            print(f"\nTotal: {len(pacotes)} app(s).")
            return pacotes
        estado, _valor = self._janela_executar(
            "Listar aplicativos", "Consultando os apps no celular...", acao)
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_5(self):
        escolha = self._janela_menu(
            "Tirar screenshot", "A imagem vai ser salva numa pasta do PC",
            [("sim", "Abrir a pasta depois de salvar", "abre no explorador"),
             ("nao", "Só salvar o arquivo", "sem abrir pasta")])
        if escolha is None:
            return None
        if escolha == "sair":
            return "sair"
        abrir = escolha == "sim"
        estado, _valor = self._janela_executar(
            "Tirar screenshot", "Capturando a tela do celular...",
            lambda: tirar_screenshot(self.adb, self.serial, abrir_pasta=abrir))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_6(self):
        def validar_xy(vs):
            for v in vs:
                if not v or not re.fullmatch(r"-?\d+", v.strip()):
                    return "Digite números inteiros para X e Y (em pixels)."
            return None
        while True:
            escolha = self._janela_menu(
                "Controlar a tela", f"Tela de {self.info.largura}x{self.info.altura} px",
                [("tocar", "Tocar em um ponto (x, y)", ""),
                 ("deslizar", "Deslizar o dedo", "x1,y1 → x2,y2"),
                 ("digitar", "Digitar texto", "no campo focado do celular"),
                 ("tecla", "Apertar uma tecla", "home, back, enter, power..."),
                 ("keyevent", "Enviar keyevent (número)", "ex.: 26 liga/desliga a tela")],
                dica="↑↓ escolher · Enter abrir · Esc voltar")
            if escolha is None:
                return None
            if escolha == "sair":
                return "sair"
            if escolha == "tocar":
                valores = self._janela_form(
                    "Tocar na tela", "Coordenadas em pixels",
                    [("X", "", "coluna, ex.: 540", "int"),
                     ("Y", "", "linha, ex.: 1200", "int")],
                    botao="Tocar", validar=validar_xy)
                if valores is None:
                    continue
                if valores == "sair":
                    return "sair"
                x, y = int(valores[0]), int(valores[1])
                estado, _v = self._janela_executar(
                    "Tocar na tela", f"Tocando em ({x}, {y})...",
                    lambda x=x, y=y: _resultado_input(
                        self.adb.shell(f"input tap {x} {y}", self.serial),
                        f"Toque em ({x}, {y}) enviado."))
                if self._resultado_ou_fim(estado):
                    return "sair"
            elif escolha == "deslizar":
                def validar_swipe(vs):
                    for v in vs[:4]:
                        if not v or not re.fullmatch(r"-?\d+", v.strip()):
                            return "Os quatro pontos precisam ser números inteiros (pixels)."
                    dur = vs[4].strip()
                    if dur and (not dur.isdigit() or not (1 <= int(dur) <= 10000)):
                        return "Duração inválida: use de 1 a 10000 ms (ou deixe 300)."
                    return None
                valores = self._janela_form(
                    "Deslizar o dedo", "Do ponto inicial até o ponto final",
                    [("X inicial", "", "pixels", "int"), ("Y inicial", "", "pixels", "int"),
                     ("X final", "", "pixels", "int"), ("Y final", "", "pixels", "int"),
                     ("Duração (ms)", "300", "1 a 10000 ms", "int")],
                    botao="Deslizar", validar=validar_swipe)
                if valores is None:
                    continue
                if valores == "sair":
                    return "sair"
                x1, y1, x2, y2 = (int(v) for v in valores[:4])
                dur = int(valores[4]) if valores[4] else 300
                cmd = f"input swipe {x1} {y1} {x2} {y2} {dur}"
                estado, _v = self._janela_executar(
                    "Deslizar o dedo", f"Deslizando ({x1},{y1}) → ({x2},{y2})...",
                    lambda cmd=cmd: _resultado_input(
                        self.adb.shell(cmd, self.serial), "Deslize enviado."))
                if self._resultado_ou_fim(estado):
                    return "sair"
            elif escolha == "digitar":
                def validar_texto(vs):
                    if not vs[0].strip():
                        return "Digite algum texto."
                    return None
                valores = self._janela_form(
                    "Digitar texto", "O texto vai pro campo que estiver focado no celular",
                    [("Texto", "", "melhor sem acentos; espaços valem", "texto")],
                    botao="Digitar", validar=validar_texto)
                if valores is None:
                    continue
                if valores == "sair":
                    return "sair"
                texto = valores[0]
                escapado = texto.replace(" ", "%s")
                estado, _v = self._janela_executar(
                    "Digitar texto", "Enviando o texto pro celular...",
                    lambda escapado=escapado: _resultado_input(
                        self.adb.shell("input text " + shlex.quote(escapado), self.serial),
                        "Texto digitado."))
                if self._resultado_ou_fim(estado):
                    return "sair"
            elif escolha == "tecla":
                vistos = set()
                itens_tecla = []
                for _nome, (codigo, rotulo) in TECLAS.items():
                    if codigo in vistos:
                        continue
                    vistos.add(codigo)
                    itens_tecla.append(("tecla_" + codigo, rotulo, f"keyevent {codigo}"))
                itens_tecla.append(("@outro", "Outro código keyevent...", "número"))
                tecla = self._janela_menu("Apertar uma tecla", "Qual tecla mandar pro celular?",
                                          itens_tecla)
                if tecla is None:
                    continue
                if tecla == "sair":
                    return "sair"
                if tecla == "@outro":
                    def validar_ke(vs):
                        if not vs[0].strip().isdigit():
                            return "Digite o número do keyevent (ex.: 26)."
                        return None
                    valores = self._janela_form(
                        "Keyevent", "Código numérico do keyevent do Android",
                        [("Código", "", "ex.: 26 (power), 3 (home)", "int")],
                        botao="Enviar", validar=validar_ke)
                    if valores is None:
                        continue
                    if valores == "sair":
                        return "sair"
                    codigo_txt = valores[0]
                    rotulo_tecla = f"Keyevent {codigo_txt}"
                else:
                    codigo_txt = tecla[len("tecla_"):]
                    rotulo_tecla = next((r for c, r in TECLAS.values() if c == codigo_txt), "Tecla")
                estado, _v = self._janela_executar(
                    "Apertar uma tecla", f"Pressionando {rotulo_tecla}...",
                    lambda codigo_txt=codigo_txt, rotulo_tecla=rotulo_tecla: _resultado_input(
                        self.adb.shell(f"input keyevent {codigo_txt}", self.serial),
                        f"Tecla {rotulo_tecla} pressionada."))
                if self._resultado_ou_fim(estado):
                    return "sair"
            elif escolha == "keyevent":
                def validar_ke2(vs):
                    if not vs[0].strip().isdigit():
                        return "Digite o número do keyevent (ex.: 26)."
                    return None
                valores = self._janela_form(
                    "Keyevent", "Código numérico do keyevent do Android",
                    [("Código", "", "ex.: 26 (power), 3 (home)", "int")],
                    botao="Enviar", validar=validar_ke2)
                if valores is None:
                    continue
                if valores == "sair":
                    return "sair"
                codigo_txt = valores[0]
                estado, _v = self._janela_executar(
                    "Keyevent", f"Enviando keyevent {codigo_txt}...",
                    lambda codigo_txt=codigo_txt: _resultado_input(
                        self.adb.shell(f"input keyevent {codigo_txt}", self.serial),
                        f"Keyevent {codigo_txt} enviado."))
                if self._resultado_ou_fim(estado):
                    return "sair"

    def _sub_7(self):
        def validar_seg(vs):
            s = vs[0].strip()
            if not s.isdigit() or not (1 <= int(s) <= 180):
                return "Digite um número de segundos entre 1 e 180."
            return None
        valores = self._janela_form(
            "Gravar vídeo da tela", "A gravação fica salva numa pasta do PC",
            [("Segundos", "10", "1 a 180 (padrão 10)", "int")],
            botao="Gravar", validar=validar_seg)
        if valores is None:
            return None
        if valores == "sair":
            return "sair"
        segundos = int(valores[0])
        estado, _valor = self._janela_executar(
            "Gravar vídeo da tela", f"Gravando a tela por {segundos}s...",
            lambda: gravar_tela(self.adb, self.serial, segundos))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_8(self):
        itens = [(chave, rotulo, caminho) for chave, (rotulo, caminho) in PASTAS_CELULAR.items()]
        itens.append(("@outro", "Outro caminho do celular", "ex.: /sdcard/Documents/contratos"))
        escolha = self._janela_menu(
            "Puxar arquivos do celular", "O que puxar do celular para o PC?", itens,
            dica="↑↓ escolher · Enter continuar · Esc voltar")
        if escolha is None:
            return None
        if escolha == "sair":
            return "sair"
        if escolha == "@outro":
            def validar_caminho(vs):
                if not vs[0].strip():
                    return "Informe o caminho no celular (ex.: /sdcard/Download)."
                if not vs[0].strip().startswith("/"):
                    return "O caminho precisa começar com / (ex.: /sdcard/Download)."
                return None
            valores = self._janela_form(
                "Outro caminho", "Caminho completo da pasta ou arquivo no celular",
                [("Caminho", "", "ex.: /sdcard/Download/contratos", "texto")],
                botao="Puxar", validar=validar_caminho)
            if valores is None:
                return None
            if valores == "sair":
                return "sair"
            remoto = valores[0]
        else:
            remoto = PASTAS_CELULAR[escolha][1]
            if escolha == "tudo":
                conf = self._janela_confirmar(
                    "Puxar TUDO do celular",
                    ["Isso copia TODO o armazenamento interno (fotos, vídeos,",
                     "downloads, WhatsApp...). Pode demorar bastante e ocupar",
                     "muito espaço no PC."])
                if conf == "sair":
                    return "sair"
                if conf != "sim":
                    return None
        estado, _valor = self._janela_executar(
            "Puxar arquivos do celular", f"Puxando {remoto}...",
            lambda: puxar_pasta(self.adb, self.serial, remoto, abrir_pasta=True, capturar=True))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_9(self):
        def validar_envio(vs):
            bruto = vs[0].strip()
            if not bruto:
                return "Informe o caminho do arquivo no PC."
            caminho = Path(bruto.strip('"').strip("'")).expanduser()
            if not caminho.is_file():
                return "Arquivo não encontrado no PC. Confira o caminho."
            return None
        valores = self._janela_form(
            "Enviar arquivo pro celular", "PC → pasta do celular",
            [("Arquivo no PC", "", "caminho completo (pode colar com aspas)", "texto"),
             ("Pasta no celular", "/sdcard/Download/", "onde salvar no aparelho", "texto")],
            botao="Enviar", validar=validar_envio)
        if valores is None:
            return None
        if valores == "sair":
            return "sair"
        arquivo, destino = valores
        estado, _valor = self._janela_executar(
            "Enviar arquivo pro celular", "Enviando o arquivo...",
            lambda: enviar_arquivo(self.adb, self.serial, arquivo, destino or "/sdcard/Download/"))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_10(self):
        def validar_apk(vs):
            bruto = vs[0].strip()
            if not bruto:
                return "Informe o caminho do arquivo .apk."
            caminho = Path(bruto.strip('"').strip("'")).expanduser()
            if not caminho.is_file():
                return "Arquivo APK não encontrado no PC. Confira o caminho."
            return None
        valores = self._janela_form(
            "Instalar APK", "Instala um arquivo .apk baixado no PC",
            [("Caminho do APK", "", "ex.: C:\\Users\\voce\\Downloads\\app.apk", "texto")],
            botao="Instalar", validar=validar_apk)
        if valores is None:
            return None
        if valores == "sair":
            return "sair"
        arquivo = valores[0]
        estado, _valor = self._janela_executar(
            "Instalar APK", "Instalando o APK no celular...",
            lambda: instalar_apk(self.adb, self.serial, arquivo))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_11(self):
        itens = [(pacote, nome, "") for _chave, (pacote, nome) in APPS.items()
                 if not pacote.startswith("@intent:")]
        itens.append(("@outro", "Outro app (nome ou pacote)", "ex.: com.spotify.music"))
        escolha = self._janela_menu(
            "Desinstalar aplicativo", "Qual aplicativo você quer desinstalar?", itens,
            dica="↑↓ escolher · Enter continuar · Esc voltar")
        if escolha is None:
            return None
        if escolha == "sair":
            return "sair"
        if escolha == "@outro":
            def validar_pac(vs):
                escolhido = resolver_app(vs[0])
                if not escolhido or escolhido[0].startswith("@intent:"):
                    return "App não reconhecido. Informe o pacote Android, ex.: com.whatsapp"
                return None
            valores = self._janela_form(
                "Desinstalar aplicativo", "Nome, apelido ou pacote do app",
                [("Aplicativo", "", "ex.: instagram ou com.spotify.music", "texto")],
                botao="Continuar", validar=validar_pac)
            if valores is None:
                return None
            if valores == "sair":
                return "sair"
            pacote, nome = resolver_app(valores[0])
        else:
            pacote, nome = escolha, ""
            for p, n, _d in itens:
                if p == escolha:
                    nome = n
                    break
        conf = self._janela_confirmar(
            "Desinstalar aplicativo",
            [f"Desinstalar {nome} ({pacote})?", "Os dados desse app serão apagados."])
        if conf == "sair":
            return "sair"
        if conf != "sim":
            return None
        estado, _valor = self._janela_executar(
            "Desinstalar aplicativo", f"Desinstalando {nome}...",
            lambda: desinstalar_app(self.adb, self.serial, pacote))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_12(self):
        def validar_aviso(vs):
            q = vs[2].strip()
            if not q.isdigit() or not (1 <= int(q) <= 10):
                return "Quantidade inválida: use de 1 a 10 notificações."
            return None
        valores = self._janela_form(
            "Avisar celular", "Notificação surpresa no celular",
            [("Mensagem", TEXTO_AVISO_PADRAO, "aparece no aviso", "texto"),
             ("Título", TITULO_AVISO_PADRAO, "cabeçalho da notificação", "texto"),
             ("Quantas vezes", "1", "1 a 10", "int")],
            botao="Enviar aviso", validar=validar_aviso)
        if valores is None:
            return None
        if valores == "sair":
            return "sair"
        mensagem, titulo_msg, qtd = valores
        vezes = int(qtd) if qtd.isdigit() else 1
        estado, _valor = self._janela_executar(
            "Avisar celular", "Mandando o aviso pro celular...",
            lambda: avisar_celular(self.adb, self.serial, mensagem or None,
                                   titulo_msg or None, vezes))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_13(self):
        return self._janela_shell()

    def _sub_14(self):
        def acao(evento):
            def primeiro(prontos):
                print(aviso(f"Vários celulares conectados; usando o primeiro ({prontos[0]['serial']})."))
                return prontos[0]["serial"]
            novo = conectar(self.adb, serial=None, timeout=0, escolher=primeiro,
                            cancelar=evento.is_set)
            if evento.is_set():
                return None
            if not novo:
                print(erro("Nenhum celular encontrado."))
                return None
            nova_info = obter_info(self.adb, novo)
            print(ok(f"Celular conectado: {novo}"))
            print()
            imprimir_info(nova_info)
            return novo, nova_info
        estado, valor = self._janela_executar(
            "Trocar de aparelho", "Procurando um celular conectado...", acao, com_evento=True)
        if self._resultado_ou_fim(estado):
            return "sair"
        if isinstance(valor, tuple) and len(valor) == 2:
            self.serial, self.info = valor
        return None

    def _sub_15(self):
        def validar_link(vs):
            if not normalizar_url(vs[0]):
                return "Link inválido. Use algo como exemplo.com ou https://exemplo.com"
            return None
        valores = self._janela_form(
            "Abrir link no celular", "O navegador padrão do celular vai abrir a página",
            [("Link", "", "ex.: https://exemplo.com", "texto")],
            botao="Abrir link", validar=validar_link)
        if valores is None:
            return None
        if valores == "sair":
            return "sair"
        url = normalizar_url(valores[0])
        estado, _valor = self._janela_executar(
            "Abrir link no celular", f"Abrindo {url}...",
            lambda: abrir_link(self.adb, self.serial, url))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_16(self):
        itens = [(chave, rotulo, dica)
                 for chave, (rotulo, _acao, dica) in CONFIGS_ANDROID.items()]
        escolha = self._janela_menu(
            "Configurações do Android", "Qual tela de configurações abrir no celular?",
            itens, dica="↑↓ escolher · Enter abrir · Esc voltar")
        if escolha is None:
            return None
        if escolha == "sair":
            return "sair"
        rotulo = CONFIGS_ANDROID[escolha][0]
        estado, _valor = self._janela_executar(
            "Configurações do Android", f"Abrindo {rotulo}...",
            lambda: abrir_config_android(self.adb, self.serial, escolha))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_17(self):
        while True:
            itens = [(chave, rotulo, f"keyevent {codigo}")
                     for chave, (rotulo, codigo) in ACOES_MIDIA.items()]
            escolha = self._janela_menu(
                "Volume e mídia", "Manda a tecla pro celular agora", itens,
                dica="↑↓ escolher · Enter enviar · Esc voltar")
            if escolha is None:
                return None
            if escolha == "sair":
                return "sair"
            rotulo = ACOES_MIDIA[escolha][0]
            estado, _valor = self._janela_executar(
                "Volume e mídia", f"{rotulo}...",
                lambda chave=escolha: enviar_midia(self.adb, self.serial, chave))
            if self._resultado_ou_fim(estado):
                return "sair"

    def _sub_18(self):
        acoes = [(chave, rotulo, dica) for chave, (rotulo, dica) in ACOES_APP.items()]
        acao = self._janela_menu(
            "Gerenciar aplicativos", "O que você quer fazer com o app?", acoes,
            dica="↑↓ escolher · Enter continuar · Esc voltar")
        if acao is None:
            return None
        if acao == "sair":
            return "sair"
        rotulo_acao = ACOES_APP[acao][0]
        itens = [(pacote, nome, "") for _chave, (pacote, nome) in APPS.items()
                 if not pacote.startswith("@intent:")]
        itens.append(("@outro", "Outro app (nome ou pacote)", "ex.: com.spotify.music"))
        escolha = self._janela_menu(
            "Gerenciar aplicativos", f"{rotulo_acao}: qual aplicativo?", itens,
            dica="↑↓ escolher · Enter continuar · Esc voltar")
        if escolha is None:
            return None
        if escolha == "sair":
            return "sair"
        if escolha == "@outro":
            def validar_pac(vs):
                escolhido = resolver_app(vs[0])
                if not escolhido or escolhido[0].startswith("@intent:"):
                    return "App não reconhecido. Informe o pacote Android, ex.: com.whatsapp"
                return None
            valores = self._janela_form(
                "Gerenciar aplicativos", "Nome, apelido ou pacote do app",
                [("Aplicativo", "", "ex.: instagram ou com.spotify.music", "texto")],
                botao="Continuar", validar=validar_pac)
            if valores is None:
                return None
            if valores == "sair":
                return "sair"
            pacote, nome = resolver_app(valores[0])
            if nome == pacote:
                for _k, (p, n) in APPS.items():
                    if p == pacote:
                        nome = n
                        break
        else:
            pacote, nome = escolha, ""
            for p, n, _d in itens:
                if p == escolha:
                    nome = n
                    break
        alvo = f"{nome} ({pacote})" if nome and nome != pacote else pacote
        confirmacoes = {
            "parar": [f"Forçar parada de {alvo}?",
                      "O app fecha na hora; nenhum dado é apagado."],
            "limpar": [f"Limpar os dados de {alvo}?",
                       "Contas, logins, cache e configurações do app serão apagados."],
            "congelar": [f"Congelar {alvo}?",
                         "O app some da gaveta e para de rodar até você reativar."],
        }
        if acao in confirmacoes:
            conf = self._janela_confirmar("Gerenciar aplicativos", confirmacoes[acao])
            if conf == "sair":
                return "sair"
            if conf != "sim":
                return None
        funcoes = {
            "parar": forcar_parada,
            "limpar": limpar_dados_app,
            "congelar": congelar_app,
            "reativar": reativar_app,
        }
        funcao = funcoes[acao]
        estado, _valor = self._janela_executar(
            "Gerenciar aplicativos", f"{rotulo_acao}: {alvo}...",
            lambda: funcao(self.adb, self.serial, pacote))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_19(self):
        estado, _valor = self._janela_executar(
            "Bateria em detalhes", "Lendo os dados da bateria...",
            lambda: detalhes_bateria(self.adb, self.serial))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_20(self):
        estado, _valor = self._janela_executar(
            "Logcat do celular", "Lendo as últimas linhas do log...",
            lambda: capturar_logcat(self.adb, self.serial))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_21(self):
        itens = [(modo, rotulo, dica) for modo, (rotulo, dica) in MODOS_ENERGIA.items()]
        escolha = self._janela_menu(
            "Reiniciar / desligar aparelho", "Escolha o que fazer com o celular", itens,
            dica="↑↓ escolher · Enter continuar · Esc voltar")
        if escolha is None:
            return None
        if escolha == "sair":
            return "sair"
        rotulo, dica = MODOS_ENERGIA[escolha]
        conf = self._janela_confirmar(
            "Reiniciar / desligar aparelho",
            [f"{rotulo}?", "O celular vai desconectar do USB e demorar um pouco.", dica])
        if conf == "sair":
            return "sair"
        if conf != "sim":
            return None
        estado, _valor = self._janela_executar(
            "Reiniciar / desligar aparelho", f"{rotulo}...",
            lambda: reiniciar_aparelho(self.adb, self.serial, escolha))
        if self._resultado_ou_fim(estado):
            return "sair"
        return None

    def _sub_22(self):
        def acao():
            nova = obter_info(self.adb, self.serial)
            caminho = salvar_relatorio(nova)
            print(ok(f"Relatório salvo em: {caminho}"))
            print()
            imprimir_info(nova)
            return nova
        estado, valor = self._janela_executar(
            "Salvar relatório do aparelho", "Lendo o aparelho e gerando o .txt...", acao)
        if self._resultado_ou_fim(estado):
            return "sair"
        if isinstance(valor, InfoCelular):
            self.info = valor
        return None


def _mostrar_prefs_visuais(prefs):
    tema = TEMAS_UI[prefs["tema"] % len(TEMAS_UI)]
    print(f"\n  Tema: {tema['nome']} ({tema['desc']})")
    print(f"  Fundo: {_nome_fundo(prefs['fundo'])} · Efeitos: {prefs['intensidade']}")
    print(f"  Moldura: {MOLDURAS[prefs['moldura']]['nome']} · "
          f"Scanlines: {'ligadas' if prefs['scanlines'] else 'desligadas'}")
    print(f"  HUD: {'ligado' if prefs['hud'] else 'desligado'} · "
          f"Aura 3D: {'ligada' if prefs['aura'] else 'desligada'} · "
          f"Glitch: {'ligado' if prefs['glitch'] else 'desligado'}")
    risada = (f"a cada {int(round(prefs['intervalo_risada']))}s"
              if prefs["risada_auto"] else "desligada")
    print(f"  Som: {'ligado' if prefs['som'] else 'desligado'} · Risada automática: {risada}")


def _salvar_prefs_visuais(prefs):
    dados = dict(prefs)
    dados["particulas"] = prefs["fundo"] != "nenhum"
    dados["intervalo_risada"] = prefs["intervalo_risada"] if prefs["risada_auto"] else 0
    _salvar_prefs_ui(dados)


def _ciclar_valor_lista(opcoes, atual, passo=1):
    try:
        i = opcoes.index(atual)
    except ValueError:
        i = 0
    return opcoes[(i + passo) % len(opcoes)]


def menu_visual_texto(escolha: int):
    # Versão em texto puro das opções 23–27 (salva as preferências que a
    # interface em tela cheia carrega quando abrir).
    if escolha == 26:
        print()
        print("  As animações da caveira (rir, gargalhada, dançar, sono e o giro 360°)")
        print("  rodam na interface em tela cheia. Abra o programa num terminal normal")
        print("  (com a interface nova) e escolha a opção 26 no menu.")
        return
    if escolha == 24:
        _mostrar_prefs_visuais(_prefs_ui_efetivas())
        print("\n  Temas disponíveis:")
        for i, tema in enumerate(TEMAS_UI, 1):
            print(f"    {i}. {tema['nome']} — {tema['desc']}")
        resp = perguntar("  Número do tema (Enter cancela): ")
        if not resp:
            return
        if resp.isdigit() and 1 <= int(resp) <= len(TEMAS_UI):
            prefs = _prefs_ui_efetivas()
            prefs["tema"] = int(resp) - 1
            _salvar_prefs_visuais(prefs)
            print(ok(f"Tema salvo: {TEMAS_UI[prefs['tema']]['nome']}."))
        else:
            print(erro("Número inválido."))
        return
    if escolha == 27:
        _mostrar_prefs_visuais(_prefs_ui_efetivas())
        print("\n  Molduras disponíveis:")
        for i, m in enumerate(MOLDURAS, 1):
            print(f"    {i}. {m['nome']} — {m['desc']}")
        resp = perguntar("  Número da moldura (Enter cancela): ")
        if not resp:
            return
        if resp.isdigit() and 1 <= int(resp) <= len(MOLDURAS):
            prefs = _prefs_ui_efetivas()
            prefs["moldura"] = int(resp) - 1
            _salvar_prefs_visuais(prefs)
            print(ok(f"Moldura salva: {MOLDURAS[prefs['moldura']]['nome']}."))
        else:
            print(erro("Número inválido."))
        return
    if escolha == 25:
        _mostrar_prefs_visuais(_prefs_ui_efetivas())
        print("\n  Efeitos de fundo disponíveis:")
        for i, (_chave, nome, desc) in enumerate(FUNDOS, 1):
            print(f"    {i}. {nome} — {desc}")
        resp = perguntar("  Número do efeito de fundo (Enter cancela): ")
        if not resp:
            return
        if resp.isdigit() and 1 <= int(resp) <= len(FUNDOS):
            prefs = _prefs_ui_efetivas()
            prefs["fundo"] = FUNDOS[int(resp) - 1][0]
            _salvar_prefs_visuais(prefs)
            print(ok(f"Fundo salvo: {_nome_fundo(prefs['fundo'])}."))
        else:
            print(erro("Número inválido."))
        return
    if escolha != 23:
        return
    while True:
        prefs = _prefs_ui_efetivas()
        _mostrar_prefs_visuais(prefs)
        print("\n  Mudar: 1 tema · 2 fundo · 3 efeitos · 4 moldura · 5 scanlines · 6 HUD")
        print("         7 aura · 8 glitch · 9 som · 10 risada · 0 voltar")
        resp = perguntar("  Opção: ")
        if resp is None or resp in ("", "0", "sair", "q"):
            return
        prefs = _prefs_ui_efetivas()
        if resp == "1":
            prefs["tema"] = (prefs["tema"] + 1) % len(TEMAS_UI)
        elif resp == "2":
            prefs["fundo"] = _ciclar_valor_lista(NOMES_FUNDOS, prefs["fundo"])
        elif resp == "3":
            prefs["intensidade"] = _ciclar_valor_lista(INTENSIDADES, prefs["intensidade"])
        elif resp == "4":
            prefs["moldura"] = (prefs["moldura"] + 1) % len(MOLDURAS)
        elif resp == "5":
            prefs["scanlines"] = not prefs["scanlines"]
        elif resp == "6":
            prefs["hud"] = not prefs["hud"]
        elif resp == "7":
            prefs["aura"] = not prefs["aura"]
        elif resp == "8":
            prefs["glitch"] = not prefs["glitch"]
        elif resp == "9":
            prefs["som"] = not prefs["som"]
        elif resp == "10":
            ciclo = ((12.0, True), (20.0, True), (30.0, True), (12.0, False))
            atual = (float(prefs["intervalo_risada"]), True) if prefs["risada_auto"] else (12.0, False)
            try:
                i = ciclo.index(atual)
            except ValueError:
                i = 0
            prefs["intervalo_risada"], prefs["risada_auto"] = ciclo[(i + 1) % len(ciclo)]
        else:
            print(aviso("Opção inválida."))
            continue
        _salvar_prefs_visuais(prefs)
        print(ok("Preferência salva."))


def _executar_opcao_menu(adb: ADB, serial: str, info: InfoCelular, escolha: int):
    # Executa uma opção do menu e devolve (serial, info) atualizados.
    if escolha == 1:
        info = obter_info(adb, serial)
        imprimir_info(info)
    elif escolha == 2:
        menu_abrir_app(adb, serial)
    elif escolha == 3:
        menu_whatsapp(adb, serial)
    elif escolha == 4:
        menu_listar_apps(adb, serial)
    elif escolha == 5:
        tirar_screenshot(adb, serial)
    elif escolha == 6:
        menu_controle(adb, serial, info)
    elif escolha == 7:
        menu_gravar(adb, serial)
    elif escolha == 8:
        menu_puxar(adb, serial)
    elif escolha == 9:
        menu_enviar(adb, serial)
    elif escolha == 10:
        menu_instalar_apk(adb, serial)
    elif escolha == 11:
        menu_desinstalar(adb, serial)
    elif escolha == 12:
        menu_avisar(adb, serial)
    elif escolha == 13:
        menu_shell(adb, serial)
    elif escolha == 14:
        novo = conectar(adb, serial=None, timeout=0)
        if novo:
            serial = novo
            info = obter_info(adb, serial)
    elif escolha == 15:
        menu_link(adb, serial)
    elif escolha == 16:
        menu_config(adb, serial)
    elif escolha == 17:
        menu_volume(adb, serial)
    elif escolha == 18:
        menu_gerenciar_apps(adb, serial)
    elif escolha == 19:
        menu_bateria(adb, serial)
    elif escolha == 20:
        menu_logcat(adb, serial)
    elif escolha == 21:
        menu_energia(adb, serial)
    elif escolha == 22:
        info = menu_relatorio(adb, serial, info)
    elif escolha in (23, 24, 25, 26, 27):
        menu_visual_texto(escolha)
    else:
        print(aviso("Opção inválida."))
    return serial, info


def _menu_simples(adb: ADB, serial: str, info: InfoCelular) -> int:
    # Menu de texto puro (usado quando o terminal não aceita a interface TUI).
    while True:
        mostrar_cabecalho(serial, info)
        print()
        mostrar_menu()
        escolha = perguntar("\n  " + cor("»", "1;36") + " Escolha uma opção: ")
        if escolha is None or escolha.lower() in ("0", "sair", "q"):
            print("\n  Até logo!")
            return 0
        validos = {str(item[0]) for item in ITENS_MENU if item[0] > 0}
        if escolha in validos:
            serial, info = _executar_opcao_menu(adb, serial, info, int(escolha))
        else:
            print(aviso("Opção inválida."))


def menu_interativo(adb: ADB) -> int:
    mostrar_banner()
    serial = conectar(adb, timeout=0)
    if not serial:
        return 1
    info = obter_info(adb, serial)

    tui_ok = bool(getattr(sys.stdin, "isatty", lambda: False)()
                  and getattr(sys.stdout, "isatty", lambda: False)())
    if tui_ok:
        try:
            while True:
                escolha = TUI(serial, info, adb=adb).executar()
                if not escolha:
                    return 0
                serial, info = _executar_opcao_menu(adb, serial, info, escolha)
        except Exception as exc:
            print(aviso(f"Não deu para abrir a interface nova ({exc}); usando o menu simples."))
    return _menu_simples(adb, serial, info)


# ---------------------------------------------------------------------------
# Linha de comando (sem menu)
# ---------------------------------------------------------------------------

def executar_cli(adb: ADB, args) -> int:
    timeout = args.timeout if args.timeout is not None else 60
    serial = conectar(adb, serial=args.serial, timeout=timeout)
    if not serial:
        return 1
    cmd = args.comando

    if cmd == "info":
        imprimir_info(obter_info(adb, serial))
        return 0
    if cmd == "abrir":
        app = resolver_app(args.app)
        if not app:
            print(erro(f"App desconhecido: {args.app}"))
            return 1
        return 0 if abrir_app(adb, serial, app[0]) else 1
    if cmd == "apps":
        pacotes = listar_apps(adb, serial, todos=args.todos)
        for p in pacotes:
            print(p)
        print(f"{len(pacotes)} aplicativo(s).", file=sys.stderr)
        return 0 if pacotes else 1
    if cmd == "screenshot":
        return 0 if tirar_screenshot(adb, serial, abrir_pasta=False) else 1
    if cmd == "whatsapp":
        return 0 if abrir_conversa_whatsapp(adb, serial, args.numero, args.mensagem) else 1
    if cmd == "puxar":
        _rotulo, remoto = PASTAS_CELULAR[args.pasta]
        return 0 if puxar_pasta(adb, serial, remoto, abrir_pasta=False) else 1
    if cmd == "apk":
        return 0 if instalar_apk(adb, serial, args.arquivo) else 1
    if cmd == "avisar":
        return 0 if avisar_celular(adb, serial, args.mensagem, args.titulo, args.vezes) else 1
    if cmd == "gravar":
        return 0 if gravar_tela(adb, serial, args.segundos, abrir_pasta=False) else 1
    if cmd == "enviar":
        return 0 if enviar_arquivo(adb, serial, args.arquivo, args.destino) else 1
    if cmd == "desinstalar":
        app = resolver_app(args.app)
        if not app or app[0].startswith("@intent:"):
            print(erro(f"App desconhecido: {args.app}"))
            return 1
        return 0 if desinstalar_app(adb, serial, app[0]) else 1
    if cmd == "shell":
        comando = " ".join(args.cmd_args).strip()
        if not comando:
            print(erro("Informe o comando. Ex.: python celular_usb.py shell wm size"))
            return 1
        r = adb.shell(comando, serial, timeout=120)
        if r.saida:
            print(r.saida, end="" if r.saida.endswith("\n") else "\n")
        if r.erro.strip():
            print(r.erro, end="" if r.erro.endswith("\n") else "\n", file=sys.stderr)
        return r.codigo
    return 0


def modo_automatico(adb: ADB, args) -> int:
    # Modo 'plug and play': espera o celular e executa a rotina completa sozinho.
    preparar_console()
    mostrar_banner()
    print(cor("  MODO AUTOMÁTICO  ·  conecte o celular via USB", "1;33"))
    print("   1) coleta as informações do aparelho e salva um relatório")
    print("   2) tira screenshot da tela")
    print("   3) manda o aviso surpresa para o celular")
    print("   4) puxa os arquivos escolhidos")
    print(f"  Tudo é salvo em: {BASE_DIR / 'backup_celular'}")

    chaves = [p.strip().lower() for p in (args.pastas or "").split(",") if p.strip()]
    invalidas = [c for c in chaves if c not in PASTAS_CELULAR]
    if invalidas:
        print(erro("Pasta desconhecida: " + ", ".join(invalidas)))
        print("  Use: " + ", ".join(PASTAS_CELULAR.keys()))
        return 1

    timeout = args.timeout if args.timeout is not None else 0
    serial = conectar(adb, serial=args.serial, timeout=timeout)
    if not serial:
        return 1
    try:
        info = obter_info(adb, serial)
        mostrar_cabecalho(serial, info)
        imprimir_info(info)
        relatorio = salvar_relatorio(info)
        print(ok(f"Relatório salvo em: {relatorio}"))

        if not args.sem_screenshot:
            print()
            tirar_screenshot(adb, serial, abrir_pasta=False)

        if not args.sem_avisar:
            print()
            avisar_celular(adb, serial, args.mensagem or None, args.titulo or None, args.vezes)

        if not args.sem_puxar:
            for chave in chaves:
                print()
                print(cor(f"  Puxando: {PASTAS_CELULAR[chave][0]}", "1;36"))
                puxar_pasta(adb, serial, PASTAS_CELULAR[chave][1], abrir_pasta=False)

        print()
        print(ok("Tudo concluído! Os arquivos ficaram salvos em backup_celular (ao lado do script)."))
        return 0
    except KeyboardInterrupt:
        print("\n  Cancelado pelo usuário (o que já foi copiado continua salvo).")
        return 130


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="celular_usb.py",
        description="Assistente para celular Android conectado por USB: detecta o aparelho, "
                    "mostra resolução/DPI e abre apps como o WhatsApp.",
        epilog=(
            "Sem nenhum comando abre o menu interativo. Exemplos:\n"
            "  python celular_usb.py\n"
            "  python celular_usb.py auto              (espera o celular e faz tudo sozinho)\n"
            "  python celular_usb.py info\n"
            "  python celular_usb.py abrir whatsapp\n"
            "  python celular_usb.py whatsapp 5511999999999 \"Oi!\"\n"
            "  python celular_usb.py avisar\n"
            "  python celular_usb.py screenshot\n"
            "  python celular_usb.py gravar 10\n"
            "  python celular_usb.py puxar dcim\n"
            "  python celular_usb.py enviar foto.jpg\n"
            "  python celular_usb.py --serial R5CT1234 info\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--serial", help="serial do aparelho (quando há mais de um conectado)")
    parser.add_argument("--timeout", type=float, default=None,
                        help="segundos esperando o celular aparecer "
                             "(padrão: 60; no modo auto: para sempre; 0 = para sempre)")
    parser.add_argument("--adb", help="caminho do executável adb (opcional)")
    sub = parser.add_subparsers(dest="comando", metavar="COMANDO")

    sub.add_parser("info", help="mostra modelo, resolução, DPI, bateria, armazenamento...")
    p = sub.add_parser("abrir", help="abre um app pelo apelido (whatsapp, instagram...) ou pacote")
    p.add_argument("app")
    p = sub.add_parser("apps", help="lista os apps instalados pelo usuário")
    p.add_argument("--todos", action="store_true", help="inclui apps do sistema")
    sub.add_parser("screenshot", help="salva um print da tela do celular no PC")
    p = sub.add_parser("whatsapp", help="abre uma conversa no WhatsApp (com mensagem opcional)")
    p.add_argument("numero", help="DDI + DDD + número, ex.: 5511999999999")
    p.add_argument("mensagem", nargs="?", help="texto já pré-preenchido na conversa")
    p = sub.add_parser("puxar", help="copia arquivos do celular para o PC (pasta backup_celular/)")
    p.add_argument("pasta", choices=list(PASTAS_CELULAR.keys()),
                   help="dcim, pictures, download, documents, music, movies, whatsapp ou tudo")
    p = sub.add_parser("apk", help="instala um APK no celular")
    p.add_argument("arquivo", help="caminho do arquivo .apk no PC")
    p = sub.add_parser("avisar", help="manda a notificação surpresa para o celular")
    p.add_argument("mensagem", nargs="?", help=f'mensagem (padrão: "{TEXTO_AVISO_PADRAO}")')
    p.add_argument("--titulo", help=f'título da notificação (padrão: "{TITULO_AVISO_PADRAO}")')
    p.add_argument("--vezes", type=int, default=1, help="quantidade de notificações (1 a 10)")
    p = sub.add_parser("gravar", help="grava um vídeo da tela do celular (padrão: 10s)")
    p.add_argument("segundos", nargs="?", type=int, default=10, help="duração em segundos (1 a 180)")
    p = sub.add_parser("enviar", help="envia um arquivo do PC para o celular")
    p.add_argument("arquivo", help="caminho do arquivo no PC")
    p.add_argument("--destino", default="/sdcard/Download/",
                   help="pasta de destino no celular (padrão: /sdcard/Download/)")
    p = sub.add_parser("desinstalar", help="desinstala um app pelo apelido ou pacote")
    p.add_argument("app")
    p = sub.add_parser("shell", help="executa um comando shell no celular, ex.: shell wm size")
    p.add_argument("cmd_args", nargs=argparse.REMAINDER, help="comando a executar")
    p = sub.add_parser("auto", help="modo automático: espera o celular e faz tudo sozinho, salvando na pasta do script")
    p.add_argument("--pastas", default="dcim,download,whatsapp",
                   help="pastas para puxar, separadas por vírgula "
                        "(dcim, pictures, download, documents, music, movies, whatsapp, tudo; "
                        "padrão: dcim,download,whatsapp)")
    p.add_argument("--sem-puxar", action="store_true", help="não copia arquivos do celular")
    p.add_argument("--sem-screenshot", action="store_true", help="não tira screenshot")
    p.add_argument("--sem-avisar", action="store_true", help="não manda o aviso surpresa")
    p.add_argument("--mensagem", help=f'mensagem do aviso (padrão: "{TEXTO_AVISO_PADRAO}")')
    p.add_argument("--titulo", help=f'título do aviso (padrão: "{TITULO_AVISO_PADRAO}")')
    p.add_argument("--vezes", type=int, default=1, help="quantidade de notificações (1 a 10)")
    return parser


def main(argv=None) -> int:
    preparar_console()
    args = construir_parser().parse_args(argv)
    adb = obter_adb(args.adb)
    if adb is None:
        return 1
    iniciar_servidor(adb)
    try:
        if args.comando is None:
            return menu_interativo(adb)
        if args.comando == "auto":
            return modo_automatico(adb, args)
        return executar_cli(adb, args)
    except KeyboardInterrupt:
        print("\n  Cancelado.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
