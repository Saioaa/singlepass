# -*- coding: utf-8 -*-
"""Temperatura del cabezal Aewa (APMB4) a traves de APRINT (guia APRINT-Remote
2.6.9 a 2.6.11). De la app MBD-F-500 (programa/aprint_cabezal.py).

  "ht": temperatura real   (ImpresoraIndice 2 + Pmb 1 + Phb 1) -> int32 C x 1000
  "hs": consigna            (igual)                            -> uint32 C x 1000
  "hS": fijar consigna      (igual + uint32 C x 1000)

TemperaturaCabezal lee la real y la consigna cada PERIODO_LECTURA_MS en un hilo
(la interfaz no espera a APRINT) y avisa con la senal lectura. fijar_consigna()
la cambia, tambien en un hilo.

Es APRINT, no el sistema de tinta (IMB): los mensajes van con [APRINT].
APRINT solo da la temperatura con el dialogo de impresion abierto y sin estar
imprimiendo una franja (error ERROR_DIALOGO_NO_DISPONIBLE): visto en la maquina
el 19/10/2026, se leia al abrir el dialogo y fallaba fuera de el o durante la
franja. Ese caso no es un fallo: solo va al fichero. Para tener lectura casi
siempre, la app deja el dialogo abierto (aprint_lectura.py). Si aun asi pasan
config.REINTENTO_DIALOGO_TEMPERATURA_S sin lectura (visto al arrancar con
Windows: APRINT recien abierto no deja abrir el dialogo), se vuelve a abrir,
nunca durante una impresion ni mientras otra orden usa el dialogo.
Si una lectura falla se sigue mostrando la ultima buena durante
VALIDEZ_ULTIMA_LECTURA_S (durante la impresion APRINT no contesta en cada
franja); pasado ese tiempo, sin dato.
"""

import struct
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

from programa import config
from programa.aewa import aprint_lectura
from programa.aewa.aprint_comunicacion import IMPRESORA_0, TAM_ENTERO, ErrorAprint, u8, u16, u32

ESCALA_MILES = 1000
PERIODO_LECTURA_MS = 5000
# "Either print dialog is not open or it is busy."
ERROR_DIALOGO_NO_DISPONIBLE = 0xC00001E9
VALIDEZ_ULTIMA_LECTURA_S = 30.0


def _direccion():
    return u16(IMPRESORA_0) + u8(config.APRINT_PMB_CABEZAL) + u8(config.APRINT_PHB_CABEZAL)


def leer_temperatura(cliente):
    valor = cliente.comando("ht", _direccion(), TAM_ENTERO)
    return struct.unpack("<i", valor)[0] / ESCALA_MILES


def leer_consigna(cliente):
    valor = cliente.comando("hs", _direccion(), TAM_ENTERO)
    return struct.unpack("<I", valor)[0] / ESCALA_MILES


def escribir_consigna(cliente, temperatura_c):
    cliente.comando("hS", _direccion() + u32(round(temperatura_c * ESCALA_MILES)))


class TemperaturaCabezalAprint(QObject):
    """Misma interfaz que gis/cabezal_pmb.TemperaturaCabezal: lectura(real, consigna),
    mensaje, fijar_consigna(grados), cerrar()."""

    lectura = Signal(object, object)      # (real, consigna) en C; None si no se pudo leer
    mensaje = Signal(str)
    _resultado = Signal(object, object)   # interno: del hilo de lectura al hilo de Qt
    _mensaje_hilo = Signal(str)           # interno: mensajes desde los hilos

    def __init__(self, aprint, parent=None):
        """aprint: Aprint (su cliente y su estado de conexion)."""
        super().__init__(parent)
        self.aprint = aprint
        self._leyendo = False
        self._error_avisado = False
        self._ultima_lectura = None       # (real, consigna, time.monotonic()) de la ultima buena
        self._ultimo_intento_dialogo = time.monotonic()   # sin lectura desde aqui
        self._timer = QTimer(self)
        self._timer.setInterval(PERIODO_LECTURA_MS)
        self._timer.timeout.connect(self.leer)
        self._resultado.connect(self._tras_leer)
        # un mensaje emitido desde un hilo iria directo a la caja de log desde ese
        # hilo: se reemite desde el hilo de Qt
        self._mensaje_hilo.connect(self.mensaje.emit)
        self.aprint.conexion_terminada.connect(self._conexion_terminada)

    def _log(self, texto):
        self.mensaje.emit(f"[APRINT] {texto}")

    def _conexion_terminada(self, conectado):
        if conectado:
            self.leer()
            self._timer.start()

    def leer(self):
        if self._leyendo or not self.aprint.conectado:
            return
        self._leyendo = True

        def tarea():
            try:
                real = leer_temperatura(self.aprint.cliente)
                consigna = leer_consigna(self.aprint.cliente)
            except (OSError, ErrorAprint) as e:
                if getattr(e, "codigo", None) == ERROR_DIALOGO_NO_DISPONIBLE:
                    self._reintentar_dialogo()
                if not self._error_avisado:   # una vez, no cada 5 s
                    self._error_avisado = True
                    if getattr(e, "codigo", None) != ERROR_DIALOGO_NO_DISPONIBLE:
                        self._mensaje_hilo.emit("[APRINT] No se puede leer la temperatura "
                                                "del cabezal")
                    print(f"[APRINT] Temperatura del cabezal: "
                          f"{self.aprint.cliente.describir(e)}")
                real = consigna = None
            else:
                self._error_avisado = False
                self._ultimo_intento_dialogo = time.monotonic()
            self._resultado.emit(real, consigna)

        threading.Thread(target=tarea, daemon=True).start()

    def _reintentar_dialogo(self):
        """En el hilo de lectura: abre de nuevo el dialogo si lleva
        REINTENTO_DIALOGO_TEMPERATURA_S sin lectura, sin impresion en marcha y
        sin otra orden usando el dialogo (si no, se deja para la siguiente)."""
        if not config.DIALOGO_ABIERTO_PARA_TEMPERATURA or self.aprint.impresion_en_marcha:
            return
        ahora = time.monotonic()
        if ahora - self._ultimo_intento_dialogo < config.REINTENTO_DIALOGO_TEMPERATURA_S:
            return
        if not self.aprint.candado_dialogo.acquire(blocking=False):
            return
        try:
            if self.aprint.impresion_en_marcha:
                return
            self._ultimo_intento_dialogo = ahora
            archivo = [f"[APRINT] Sin temperatura desde hace "
                       f"{config.REINTENTO_DIALOGO_TEMPERATURA_S:g} s: se abre de nuevo el "
                       "dialogo de impresion"]
            aprint_lectura.cerrar_dialogo(self.aprint.cliente, archivo)
            aprint_lectura.reabrir_dialogo(self.aprint.cliente, archivo)
        finally:
            self.aprint.candado_dialogo.release()
        for linea in archivo:
            print(linea)

    def _tras_leer(self, real, consigna):
        self._leyendo = False
        ahora = time.monotonic()
        if real is not None:
            self._ultima_lectura = (real, consigna, ahora)
        elif self._ultima_lectura is not None:
            real_ant, consigna_ant, t_ant = self._ultima_lectura
            if ahora - t_ant <= VALIDEZ_ULTIMA_LECTURA_S:
                real, consigna = real_ant, consigna_ant   # se mantiene la ultima buena
            else:
                self._ultima_lectura = None
        self.lectura.emit(real, consigna)

    def fijar_consigna(self, temperatura_c):
        if not self.aprint.conectado:
            self._log("APRINT no conectado: no se puede fijar la temperatura")
            return

        def tarea():
            try:
                escribir_consigna(self.aprint.cliente, temperatura_c)
            except (OSError, ErrorAprint) as e:
                self._mensaje_hilo.emit(f"[APRINT] No se ha podido fijar la temperatura: "
                                  f"{self.aprint.cliente.describir(e)}")
                return
            self._mensaje_hilo.emit(f"[APRINT] Temperatura objetivo del cabezal: "
                                    f"{temperatura_c:g} ºC")

        threading.Thread(target=tarea, daemon=True).start()

    def cerrar(self):
        self._timer.stop()
