# -*- coding: utf-8 -*-
"""Selector de la fuente de temperatura del cabezal.

La temperatura puede venir del Print Controller de GIS (gis/cabezal_pmb.py,
cabezales PMB) o de APRINT (aewa/aprint_cabezal.py, cabezal Aewa en APMB4).
Las dos clases tienen la misma interfaz; este selector la ofrece a la pagina
de tinta y reenvia solo la fuente activa, que la ventana principal elige segun
los modulos activos en Programa (APMB4 -> APRINT; si no, PMB).
"""

from functools import partial

from PySide6.QtCore import QObject, Signal

FUENTE_PMB = "PMB"
FUENTE_APRINT = "APRINT"


class SelectorTemperatura(QObject):

    lectura = Signal(object, object)   # (real, consigna) de la fuente activa
    mensaje = Signal(str)

    def __init__(self, fuentes, activa, parent=None):
        """fuentes: {nombre: objeto con lectura, mensaje, fijar_consigna, cerrar}."""
        super().__init__(parent)
        self._fuentes = fuentes
        self._activa = activa
        self._ultimas = {nombre: (None, None) for nombre in fuentes}
        for nombre, fuente in fuentes.items():
            fuente.lectura.connect(partial(self._lectura, nombre))
            fuente.mensaje.connect(self.mensaje.emit)

    @property
    def activa(self):
        return self._activa

    def usar(self, nombre):
        """Cambia la fuente activa; la interfaz recibe al momento su ultima lectura."""
        if nombre == self._activa or nombre not in self._fuentes:
            return
        self._activa = nombre
        self.mensaje.emit(f"[CABEZAL] Temperatura del cabezal por {nombre}")
        self.lectura.emit(*self._ultimas[nombre])

    def _lectura(self, nombre, real, consigna):
        self._ultimas[nombre] = (real, consigna)
        if nombre == self._activa:
            self.lectura.emit(real, consigna)

    def fijar_consigna(self, grados):
        self._fuentes[self._activa].fijar_consigna(grados)

    def cerrar(self):
        for fuente in self._fuentes.values():
            fuente.cerrar()
