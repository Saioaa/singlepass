# -*- coding: utf-8 -*-
"""Arranque de APRINT desde la app (solo Windows).

La app conecta con APRINT por TCP (aprint_comunicacion). Si no responde,
Aprint.conectar usa este modulo: si APRINT no esta abierto lo abre (minimizado
u oculto segun config.MODO_ARRANQUE_APRINT) y espera a que escuche.

  buscar_ejecutable()   ruta de APRINT (config.RUTA_APRINT o busqueda)
  en_ejecucion(ruta)    True si hay un proceso con ese ejecutable
  abrir(ruta, modo)     lanza APRINT sin bloquear y sin consola

Opciones de linea de comandos de APRINT (guia APRINT-Remote 2.5):
  -hidden  sin ventana; se cierra con QuitAPRINT ("gq" por el protocolo remoto)
"""

import subprocess
import sys
from pathlib import Path

from programa import config

ES_WINDOWS = sys.platform == "win32"

# ===== BUSQUEDA DEL EJECUTABLE =====
PATRON_EJECUTABLE = "APRINT*.exe"
NOMBRE_PREFERIDO = "aprint.exe"
# ejecutables de la instalacion que no son APRINT (desinstalador, utilidades remotas)
EXCLUIR_SI_CONTIENE = ("remote", "unins", "setup", "update")
PROFUNDIDAD_BUSQUEDA = 4          # carpeta/APRINT.exe ... carpeta/AEWA/APRINT/bin/APRINT.exe

# ===== MODOS DE ARRANQUE =====
MODO_MINIMIZADO = "minimizado"
MODO_OCULTO = "oculto"
OPCION_OCULTO = "-hidden"
SW_SHOWMINNOACTIVE = 7            # minimizada y sin quitar el foco a la app

# ===== PROCESOS =====
COMANDO_TAREAS = "tasklist"
TIMEOUT_TAREAS_S = 10.0
CODIFICACION_CONSOLA = "mbcs" if ES_WINDOWS else "utf-8"


def _sin_consola():
    """Flags de subprocess para no abrir ventana de consola (con --windowed)."""
    return subprocess.CREATE_NO_WINDOW if ES_WINDOWS else 0


def _valido(ruta):
    nombre = ruta.name.lower()
    return not any(texto in nombre for texto in EXCLUIR_SI_CONTIENE)


def buscar_ejecutable():
    """Ruta de APRINT o None. Usa config.RUTA_APRINT si esta puesta."""
    if config.RUTA_APRINT is not None:
        ruta = Path(config.RUTA_APRINT)
        return ruta if ruta.is_file() else None
    candidatos = []
    for carpeta in config.CARPETAS_BUSQUEDA_APRINT:
        if not carpeta.is_dir():
            continue
        for nivel in range(PROFUNDIDAD_BUSQUEDA):
            patron = "/".join(["*"] * nivel + [PATRON_EJECUTABLE])
            try:
                candidatos += [r for r in carpeta.glob(patron) if r.is_file() and _valido(r)]
            except OSError:      # carpetas sin permiso de lectura
                continue
    if not candidatos:
        return None
    # primero APRINT.exe exacto; si hay varias versiones, la mas reciente
    candidatos.sort(key=lambda r: (r.name.lower() == NOMBRE_PREFERIDO, r.stat().st_mtime),
                    reverse=True)
    return candidatos[0]


def en_ejecucion(ruta):
    """True si hay un proceso con el nombre de ese ejecutable (None si no se sabe)."""
    if not ES_WINDOWS:
        return None
    try:
        salida = subprocess.run(
            [COMANDO_TAREAS, "/FI", f"IMAGENAME eq {ruta.name}", "/NH"],
            capture_output=True, timeout=TIMEOUT_TAREAS_S, creationflags=_sin_consola())
    except (OSError, subprocess.SubprocessError):
        return None
    return ruta.name.lower() in salida.stdout.decode(CODIFICACION_CONSOLA, "replace").lower()


def abrir(ruta, modo=None):
    """Lanza APRINT y vuelve enseguida (no espera a que arranque). Devuelve el
    subprocess.Popen (para cerrar_proceso al salir). OSError si falla."""
    modo = modo or config.MODO_ARRANQUE_APRINT
    argumentos = [str(ruta)]
    opciones = {"cwd": str(ruta.parent)}   # APRINT busca sus ficheros junto al .exe
    if modo == MODO_OCULTO:
        argumentos.append(OPCION_OCULTO)
    elif ES_WINDOWS:
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = SW_SHOWMINNOACTIVE
        opciones["startupinfo"] = info
    if ES_WINDOWS:
        # que APRINT no se cierre con la app ni herede su consola
        opciones["creationflags"] = subprocess.DETACHED_PROCESS | \
            subprocess.CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen(argumentos, close_fds=True, **opciones)


# ===== CIERRE DEL PROCESO =====
# Tras QuitAPRINT ("gq") APRINT deberia terminar solo; si se queda (un mensaje
# de "guardar el job" sin nadie que lo conteste, por ejemplo) se termina el proceso.
CIERRE_NORMAL = "cerrado"
CIERRE_FORZADO = "terminado a la fuerza"
ESPERA_TRAS_MATAR_S = 2.0


def cerrar_proceso(proceso, espera_s):
    """Espera hasta espera_s a que termine el proceso abierto con abrir(); si
    sigue vivo lo mata. Devuelve CIERRE_NORMAL, CIERRE_FORZADO o None si no
    habia proceso (APRINT no lo abrio la app)."""
    if proceso is None:
        return None
    try:
        proceso.wait(timeout=espera_s)
        return CIERRE_NORMAL
    except subprocess.TimeoutExpired:
        pass
    try:
        proceso.kill()
        proceso.wait(timeout=ESPERA_TRAS_MATAR_S)
    except (OSError, subprocess.SubprocessError):
        pass
    return CIERRE_FORZADO


# ===== MINIMIZAR LA VENTANA =====
# APRINT no siempre respeta el arranque minimizado (o ya estaba abierto a la vista):
# tras conectar se minimizan sus ventanas visibles por el PID de sus procesos.
SW_MINIMIZE = 6


def _pids(ruta):
    """PIDs de los procesos con el nombre del ejecutable (vacio si no se sabe)."""
    if not ES_WINDOWS:
        return []
    try:
        salida = subprocess.run(
            [COMANDO_TAREAS, "/FI", f"IMAGENAME eq {ruta.name}", "/NH", "/FO", "CSV"],
            capture_output=True, timeout=TIMEOUT_TAREAS_S, creationflags=_sin_consola())
    except (OSError, subprocess.SubprocessError):
        return []
    pids = []
    for linea in salida.stdout.decode(CODIFICACION_CONSOLA, "replace").splitlines():
        campos = [c.strip('"') for c in linea.split('","')]
        if len(campos) > 1 and campos[0].lower() == ruta.name.lower() and campos[1].isdigit():
            pids.append(int(campos[1]))
    return pids


def minimizar(ruta):
    """Minimiza las ventanas visibles de APRINT. Numero de ventanas minimizadas."""
    if not ES_WINDOWS:
        return 0
    import ctypes
    from ctypes import wintypes
    pids = set(_pids(ruta))
    if not pids:
        return 0
    usuario = ctypes.windll.user32
    minimizadas = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def por_ventana(hwnd, _parametro):
        pid = wintypes.DWORD()
        usuario.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and usuario.IsWindowVisible(hwnd) and not usuario.IsIconic(hwnd):
            usuario.ShowWindow(hwnd, SW_MINIMIZE)
            minimizadas.append(hwnd)
        return True

    usuario.EnumWindows(por_ventana, 0)
    return len(minimizadas)
