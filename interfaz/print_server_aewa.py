# -*- coding: utf-8 -*-
"""Pagina Print Server AEWA: la logica comun de print_server.py (PrintServer con
WIDGETS_AEWA) sobre la board APMB4 (programa/aewa/board_aewa.py, APRINT), mas
lo propio de esta pagina:

  - desplegables de resolucion (select_res_horizontal, select_res_vertical) con
    las opciones de la impresora "Singlepass BW" de APRINT: fijan la resolucion
    de la board y, con ella, el tamano de la imagen en la mesa; se guardan en
    ajustes.json. Cambiarlas invalida el render, como cambiar de modo en GIS.
  - Nueva imagen abre solo PDF (lo que imprime APRINT); el tamano fisico es el
    de la pagina del PDF, no depende de la resolucion. La mesa muestra la
    primera pagina renderizada.
  - labelInfo_impresion: recuadro con el trabajo, la resolucion, la imagen en la
    mesa, el offset hasta el cabezal, la velocidad de Programa (y la frecuencia
    de disparo que supone) y los Printer Settings leidos de APRINT, con avisos.
    Se refresca con cada cambio (senal cambiado de PrintServer) y al conectar.
  - test_cabezal: pone el PNG del test (config.RUTA_TEST_CABEZAL, 1280 filas =
    boquillas a 600 dpi) a 600 x 600 dpi en la posicion fija de la mesa y lo
    renderiza; se imprime con START PRINT como cualquier trabajo.
  - texto_variable: "Insertar Texto" (texto_variable.py): texto libre y
    parametros (resolucion, velocidad, curado) como recuadro en la mesa,
    arrastrable y escalable por las esquinas (Supr lo quita). Va al job como
    PDF propio (programa/aewa/texto_trabajo.py), segundo objeto, con la misma
    orientacion que la imagen. Mover, redimensionar o editar el texto invalida
    el render; con parametros marcados, el texto sigue a los valores actuales.

Una sola pasada y la velocidad la fija la pagina Programa: sin desplegables de
pasos ni de velocidad.
"""

import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPalette, QPixmap
from PySide6.QtPdf import QPdfDocument

from programa import config
from programa.aewa.aprint_propiedades import (MODO_IMPRESION_EXTERNO, NOMBRES_MODO_IMPRESION,
                                              aviso_filas, _version)
from programa.aewa.texto_trabajo import TextoTrabajo, componer_lineas, fuente_disponible, trazado_mm
from programa.gis.board import ESTADO_LISTO, ESTADO_SIN_TRABAJO, calcular_offset_x
from interfaz.print_server import (MOTIVO_MODO_CAMBIADO, MOTIVO_TEXTO, TEXTOS_PRINT_AEWA,
                                   WIDGETS_AEWA, PrintServer)
from interfaz.texto_variable import ACEPTAR, QUITAR, VentanaTexto

SUFIJO_DPI = "dpi"
FILTRO_PDF = "PDF (*.pdf)"
EXTENSION_PDF = ".pdf"
PAGINA_IMPRESION = 0
PUNTOS_POR_PULGADA = 72
MM_POR_PUNTO = config.MM_POR_PULGADA / PUNTOS_POR_PULGADA
PX_POR_MM_VISTA = 4.0        # resolucion de la vista en la mesa (solo para verla)
LADO_MAX_VISTA_PX = 4000
COLOR_FONDO_VISTA = Qt.white # el PDF puede tener fondo transparente: sobre blanco
ESTILO_INFO_EXTRA = "font-size: 14px; font-family: nunito; color: #333333; padding: 8px;"
# Desplegable de resolucion con una sola opcion: se ve como un valor fijo (gris,
# letra blanca, sin flecha) y el tooltip dice por que no se puede cambiar.
# La hoja del .ui son declaraciones sueltas: para anadir reglas con estado hay
# que envolverla en "QComboBox { ... }" (si no, "Could not parse stylesheet").
ESTILO_DESPLEGABLE_FIJO = """QComboBox {{ {hoja_ui} }}
QComboBox:disabled {{ background-color: #B5B5B5; color: #FFFFFF; border-color: #8A8A8A; }}
QComboBox::drop-down:disabled {{ width: 0px; border: none; }}
QComboBox::down-arrow:disabled {{ image: none; }}"""
COLOR_TEXTO_DESPLEGABLE_FIJO = QColor("#FFFFFF")   # por si el estilo nativo ignora "color" en :disabled
TOOLTIP_RESOLUCION_FIJA = ("Resolucion horizontal fija: la determina el paso de boquillas "
                           "del cabezal ({dpi} dpi)")
TEXTO_SIN_DATO = "---"
DECIMALES_MM = 2
MICRAS_POR_MM = 1000
HZ_POR_KHZ = 1000
SEPARADOR = "  \u00b7  "
SEPARADOR_LINEAS_LOG = " | "
TOLERANCIA_TEXTO = 0.01      # mm o pt: por debajo no cuenta como cambio
CLAVE_RES_HORIZONTAL = "res_horizontal"
CLAVE_RES_VERTICAL = "res_vertical"


def leer_pdf(ruta):
    """(pixmap de la primera pagina, ancho_mm, alto_mm, paginas). ValueError si no abre."""
    documento = QPdfDocument()
    error = documento.load(str(ruta))
    if error != QPdfDocument.Error.None_ or documento.pageCount() < 1:
        raise ValueError(f"no se puede abrir el PDF ({error.name})")
    tamano_pt = documento.pagePointSize(PAGINA_IMPRESION)
    ancho_mm = tamano_pt.width() * MM_POR_PUNTO
    alto_mm = tamano_pt.height() * MM_POR_PUNTO
    escala = min(PX_POR_MM_VISTA, LADO_MAX_VISTA_PX / max(ancho_mm, alto_mm))
    tamano_px = QSize(max(1, round(ancho_mm * escala)), max(1, round(alto_mm * escala)))
    pagina = documento.render(PAGINA_IMPRESION, tamano_px)
    vista = QImage(tamano_px, QImage.Format_RGB32)
    vista.fill(COLOR_FONDO_VISTA)
    pintor = QPainter(vista)
    pintor.drawImage(0, 0, pagina)
    pintor.end()
    paginas = documento.pageCount()
    documento.close()
    return QPixmap.fromImage(vista), ancho_mm, alto_mm, paginas


class PrintServerAewa(PrintServer):

    FILTRO_ARCHIVOS = FILTRO_PDF
    TITULO_ARCHIVO = "Nueva imagen (PDF)"

    def __init__(self, ui, board, cabezales_activos, posicion_eje, iniciar_programa,
                 parar_programa, programa_en_marcha, velocidad_impresion, valores_curado,
                 parent=None):
        """velocidad_impresion: callable -> mm/s de la pagina Programa, o None.
        valores_curado: callable -> (pasadas, potencia NIR, potencia secador)."""
        super().__init__(ui, [board], cabezales_activos, posicion_eje, iniciar_programa,
                         parar_programa, programa_en_marcha, widgets=WIDGETS_AEWA,
                         textos_print=TEXTOS_PRINT_AEWA, parent=parent)
        self.board = board
        self._velocidad_impresion = velocidad_impresion
        self._valores_curado = valores_curado

        # ===== texto =====
        self._texto = None                      # TextoTrabajo o None
        self._texto_render = None               # (x, y, puntos, lineas) del ultimo render
        self.ventana_texto = VentanaTexto(self.mesa.window())
        self.mesa.texto_cambiado.connect(self._texto_cambiado)
        self.mesa.texto_borrado.connect(self._borrar_texto)
        ui.texto_variable.clicked.connect(self.insertar_texto)

        # ===== recuadro de informacion =====
        info = ui.labelInfo_impresion
        info.setStyleSheet(info.styleSheet() + "\n" + ESTILO_INFO_EXTRA)
        info.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        info.setWordWrap(True)
        self.cambiado.connect(self.refrescar_info)
        board.aprint.conexion_terminada.connect(self.refrescar_info)

        # ===== resoluciones =====
        for dpi in config.RESOLUCIONES_HORIZONTALES_AEWA_DPI:
            ui.select_res_horizontal.addItem(f"{dpi} {SUFIJO_DPI}", dpi)
        for dpi in config.RESOLUCIONES_VERTICALES_AEWA_DPI:
            ui.select_res_vertical.addItem(f"{dpi} {SUFIJO_DPI}", dpi)
        # con una sola opcion el desplegable no tiene nada que elegir: se muestra fijo
        for combo in (ui.select_res_horizontal, ui.select_res_vertical):
            if combo.count() == 1:
                combo.setEnabled(False)
                combo.setStyleSheet(ESTILO_DESPLEGABLE_FIJO.format(hoja_ui=combo.styleSheet()))
                paleta = combo.palette()
                for rol in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
                    paleta.setColor(QPalette.Disabled, rol, COLOR_TEXTO_DESPLEGABLE_FIJO)
                combo.setPalette(paleta)
                combo.setToolTip(TOOLTIP_RESOLUCION_FIJA.format(dpi=combo.currentData()))
        self._seleccionar(ui.select_res_vertical, config.RESOLUCION_VERTICAL_AEWA_POR_DEFECTO)
        ui.select_res_horizontal.currentIndexChanged.connect(self._resolucion_cambiada)
        ui.select_res_vertical.currentIndexChanged.connect(self._resolucion_cambiada)
        self._aplicar_resolucion()
        self.refrescar_info()

        ui.test_cabezal.clicked.connect(self.test_cabezal)

    # ===== imagen (PDF; el test de cabezal es un PNG) =====
    def _abrir_archivo(self, ruta):
        if not ruta.lower().endswith(EXTENSION_PDF):
            return super()._abrir_archivo(ruta)   # mapa de bits: pixeles / dpi del modo
        pixmap, ancho_mm, alto_mm, paginas = leer_pdf(ruta)
        if paginas > 1:
            self.registrar(f"[PRINT SERVER] AVISO: el PDF tiene {paginas} paginas, se usa la primera")
        return pixmap, (ancho_mm, alto_mm)

    # ===== test de cabezal =====
    def test_cabezal(self):
        """Trabajo de test del cabezal: PNG de la app, resolucion y posicion fijas, y render."""
        if not os.path.isfile(config.RUTA_TEST_CABEZAL):
            self.registrar(f"[TEST] Falta la imagen del test de cabezal: {config.RUTA_TEST_CABEZAL}")
            return
        self._seleccionar(self.ui.select_res_horizontal, config.TEST_CABEZAL_RES_HORIZONTAL_DPI)
        self._seleccionar(self.ui.select_res_vertical, config.TEST_CABEZAL_RES_VERTICAL_DPI)
        if not self.cargar_archivo(config.RUTA_TEST_CABEZAL, config.TEST_CABEZAL_X_MM,
                                   config.TEST_CABEZAL_Y_MM):
            return
        self._quitar_texto()               # el test va sin texto
        self.registrar("[TEST] Test de cabezal en la mesa: renderizando")
        self.generar_trabajo()

    # ===== texto =====
    def _valores_texto(self):
        pasadas, potencia_nir, potencia_secador = self._valores_curado()
        return {"res_horizontal": self.res_horizontal(), "res_vertical": self.res_vertical(),
                "velocidad": self._velocidad_impresion(), "pasadas_curado": pasadas,
                "potencia_nir": potencia_nir, "potencia_secador": potencia_secador}

    def insertar_texto(self):
        actual = self._texto
        accion, contenido, parametros = self.ventana_texto.editar(
            actual.contenido if actual else "", actual.parametros if actual else [],
            self._valores_texto(), actual is not None)
        if accion == QUITAR:
            self._quitar_texto()
            self.registrar("[TEXTO] Quitado")
            return
        if accion != ACEPTAR:
            return
        lineas = componer_lineas(contenido, parametros, self._valores_texto())
        x_mm = y_mm = None                 # al editarlo conserva posicion y tamano
        if actual is None:
            self._texto = TextoTrabajo(contenido=contenido, parametros=parametros, lineas=lineas)
            x_mm, y_mm = self._posicion_inicial_texto()
        else:
            actual.contenido, actual.parametros, actual.lineas = contenido, parametros, lineas
        self._mostrar_texto(x_mm, y_mm)
        self._invalidar_por_texto()
        self.registrar(f"[TEXTO] {SEPARADOR_LINEAS_LOG.join(lineas)} ({self._texto.puntos:g} pt): "
                       "ajusta el tamaño con las esquinas")
        if not fuente_disponible():
            self.registrar(f"[TEXTO] AVISO: no está la fuente {config.TEXTO_FUENTE}, se usa otra")

    def _posicion_inicial_texto(self):
        """Debajo de la imagen (la mesa lo recorta si no cabe), o en el origen."""
        geometria = self.mesa.posicion_imagen_mm()
        if geometria is None or self.alto_imagen_mm is None:
            return 0.0, 0.0
        x_mm, y_mm = geometria
        return x_mm, y_mm + self.alto_imagen_mm + config.TEXTO_SEPARACION_MM

    def _mostrar_texto(self, x_mm=None, y_mm=None):
        t = self._texto
        trazado, ancho_mm, alto_mm = trazado_mm(t.lineas, t.puntos)
        self.mesa.mostrar_texto(trazado, ancho_mm, alto_mm, t.puntos, x_mm, y_mm)

    def _texto_cambiado(self, x_mm, y_mm, puntos):
        """La mesa avisa al ponerlo, moverlo o redimensionarlo."""
        if self._texto is None:
            return
        _, _, ancho_mm, alto_mm, _ = self.mesa.geometria_texto()
        t = self._texto
        t.x_mm, t.y_mm, t.puntos, t.ancho_mm, t.alto_mm = x_mm, y_mm, puntos, ancho_mm, alto_mm
        self._invalidar_por_texto()
        self.refrescar_info()

    def _invalidar_por_texto(self):
        """Render descartado si el texto ya no es el renderizado."""
        if not self.hay_render():
            return
        t = self._texto
        actual = None if t is None else (t.x_mm, t.y_mm, t.puntos, tuple(t.lineas))
        render = self._texto_render
        if actual is None or render is None:
            igual = actual is render
        else:
            igual = (actual[3] == render[3] and all(abs(a - b) <= TOLERANCIA_TEXTO
                                                     for a, b in zip(actual[:3], render[:3])))
        if not igual:
            self.invalidar_render(MOTIVO_TEXTO)

    def _borrar_texto(self):
        """Supr sobre el texto en la mesa."""
        if self._texto is None or self._programa_en_marcha():
            return
        self._quitar_texto()
        self.registrar("[TEXTO] Quitado")

    def _quitar_texto(self):
        if self._texto is None:
            return
        self._texto = None
        self.mesa.quitar_texto()
        self._invalidar_por_texto()
        self.refrescar_info()

    def _actualizar_texto(self):
        """Con parametros marcados, el texto sigue a los valores actuales."""
        t = self._texto
        if t is None or not t.parametros or self._programa_en_marcha():
            return
        lineas = componer_lineas(t.contenido, t.parametros, self._valores_texto())
        if lineas == t.lineas:
            return
        t.lineas = lineas
        self._mostrar_texto()
        self._invalidar_por_texto()
        print(f"[TEXTO] Actualizado: {SEPARADOR_LINEAS_LOG.join(lineas)}")

    def _texto_trabajo(self):
        if self._texto is None or not self.mesa.tiene_texto():
            self._texto_render = None
            return None
        t = self._texto
        self._texto_render = (t.x_mm, t.y_mm, t.puntos, tuple(t.lineas))
        return t

    def limpiar_imagen(self):
        super().limpiar_imagen()
        self._quitar_texto()

    # ===== recuadro de informacion =====
    def refrescar_info(self, *_):
        lineas = []
        if self.ruta_imagen is None:
            trabajo = TEXTO_SIN_DATO
        else:
            nombre = os.path.basename(self.ruta_imagen)
            if self.board.estado == ESTADO_LISTO:
                trabajo = f"{nombre}  [ARMADO]"
            elif self.board.estado != ESTADO_SIN_TRABAJO:
                trabajo = f"{nombre}  [RENDERIZADO]"
            else:
                trabajo = f"{nombre}  [SIN RENDERIZAR]"
        lineas.append(f"Trabajo: {trabajo}")
        lineas.append(f"Resolución: {self.res_horizontal()} x {self.res_vertical()} dpi (H x V)")
        if self._texto is not None and self.mesa.tiene_texto():
            t = self._texto
            lineas.append(f"Texto: {SEPARADOR_LINEAS_LOG.join(t.lineas)}{SEPARADOR}{t.puntos:g} pt"
                          f"{SEPARADOR}{t.ancho_mm:.{DECIMALES_MM}f} x {t.alto_mm:.{DECIMALES_MM}f} mm "
                          f"en X {t.x_mm:.{DECIMALES_MM}f}{SEPARADOR}Y {t.y_mm:.{DECIMALES_MM}f} mm")

        geometria = self.mesa.posicion_imagen_mm()
        if geometria is not None and self.ancho_imagen_mm is not None:
            x_mm, y_mm = geometria
            lineas.append(f"Imagen: {self.ancho_imagen_mm:.{DECIMALES_MM}f} x "
                          f"{self.alto_imagen_mm:.{DECIMALES_MM}f} mm en X {x_mm:.{DECIMALES_MM}f}"
                          f"{SEPARADOR}Y {y_mm:.{DECIMALES_MM}f} mm")
            activas = self.boards_activas()
            if activas:
                _board, x_cabezal_mm = activas[0]
                offset_mm = calcular_offset_x(x_cabezal_mm, x_mm, self.ancho_imagen_mm)
                lineas.append(f"Cabezal APMB4 a {x_cabezal_mm:.{DECIMALES_MM}f} mm{SEPARADOR}"
                              f"offset {offset_mm:.{DECIMALES_MM}f} mm{SEPARADOR}cubre Y "
                              f"{config.Y_CABEZAL_AEWA_MM:g} a "
                              f"{config.Y_CABEZAL_AEWA_MM + config.ANCHO_CABEZAL_AEWA_MM:.{DECIMALES_MM}f} mm")
                if offset_mm < 0:
                    lineas.append("AVISO: la imagen queda bajo el cabezal antes del print go")
                if y_mm < config.Y_CABEZAL_AEWA_MM or \
                        y_mm + self.alto_imagen_mm > config.Y_CABEZAL_AEWA_MM + config.ANCHO_CABEZAL_AEWA_MM:
                    lineas.append("AVISO: la imagen sobresale del cabezal en Y")
            else:
                lineas.append("AVISO: ningún APMB4 activo en Programa")

        velocidad = self._velocidad_impresion()
        if velocidad:
            frecuencia_hz = self.res_vertical() * velocidad / config.MM_POR_PULGADA
            lineas.append(f"Velocidad (Programa): {velocidad:g} mm/s{SEPARADOR}disparo "
                          f"{frecuencia_hz / HZ_POR_KHZ:.1f} kHz a {self.res_vertical()} dpi")
        else:
            lineas.append("Velocidad (Programa): sin definir")

        aprint = self.board.aprint
        if not aprint.conectado:
            lineas.append("APRINT: no conectado")
        else:
            p = aprint.cliente.propiedades
            if not p:
                lineas.append("APRINT: conectado")
            else:
                modo = NOMBRES_MODO_IMPRESION.get(p.get("modo_impresion"), p.get("modo_impresion"))
                version = _version(p["version"]) if p.get("version") is not None else ""
                lineas.append(f"APRINT {version}: {p.get('dpi_horizontal'):g} x "
                              f"{p.get('dpi_vertical'):g} dpi{SEPARADOR}disparo {modo}{SEPARADOR}"
                              f"encoder {p.get('resolucion_encoder'):g} dpi")
                retardo = p.get("retardo_impresion_um")
                if retardo:
                    lineas.append(f"AVISO: retardo de impresión en APRINT {retardo / MICRAS_POR_MM:g} mm "
                                  "(el offset ya va en el job: debería ser 0)")
                if p.get("modo_impresion") not in (None, MODO_IMPRESION_EXTERNO):
                    lineas.append("AVISO: Printing mode debe ser Single pass - External trigger")
                aviso = aviso_filas(p)
                if aviso:
                    lineas.append(f"AVISO: {aviso}")
        self.ui.labelInfo_impresion.setText("\n".join(lineas))

    # ===== resoluciones =====
    def res_horizontal(self):
        return self.ui.select_res_horizontal.currentData()

    def res_vertical(self):
        return self.ui.select_res_vertical.currentData()

    def _resolucion_cambiada(self, _indice):
        self.invalidar_render(MOTIVO_MODO_CAMBIADO)
        self._aplicar_resolucion()
        self._actualizar_texto()
        self.refrescar_info()

    def parametros_programa_cambiados(self):
        """Velocidad o curado de Programa editados: texto con parametros e info."""
        self._actualizar_texto()
        self.refrescar_info()

    def _aplicar_resolucion(self):
        self.board.seleccionar_resolucion(self.res_horizontal(), self.res_vertical())

    # ===== persistencia (la gestiona la ventana principal) =====
    # (no se llaman estado/restaurar: PrintServer ya tiene el atributo estado, el conjunto
    # de las boards, y lo taparian)
    def ajustes(self):
        return {CLAVE_RES_HORIZONTAL: self.res_horizontal(),
                CLAVE_RES_VERTICAL: self.res_vertical()}

    def restaurar_ajustes(self, estado):
        estado = estado or {}
        self._seleccionar(self.ui.select_res_horizontal, estado.get(CLAVE_RES_HORIZONTAL))
        self._seleccionar(self.ui.select_res_vertical, estado.get(CLAVE_RES_VERTICAL))

    @staticmethod
    def _seleccionar(combo, dato):
        indice = combo.findData(dato)
        if indice >= 0:
            combo.setCurrentIndex(indice)
