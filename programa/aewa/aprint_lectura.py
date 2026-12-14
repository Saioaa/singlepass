# -*- coding: utf-8 -*-
"""Dialogo de impresion de APRINT abierto para leer la temperatura del cabezal.

APRINT solo contesta "ht" / "hs" (aprint_cabezal.py) con el dialogo de impresion
abierto, y el dialogo solo se abre con un job en la vista. Por eso la app lo
deja abierto siempre que no lo necesita cerrado:
  - al conectar: job de lectura (PDF en blanco, config.RUTA_PDF_LECTURA; se crea
    si falta) y dialogo abierto
  - al preparar un trabajo (board_aewa.py): se cierra al empezar y queda
    abierto al terminar, ya con el job del trabajo
  - al armar (board_aewa.py): se cierra y se abre para "ps"; al desarmar,
    "px", se cierra y se abre de nuevo con el mismo job
  - al salir de la app se cierra
Las ordenes que abren y cierran el dialogo se hacen con Aprint.candado_dialogo
(cada una en su hilo): asi no se cruzan. Las lecturas de temperatura no lo usan.

Con config.DIALOGO_ABIERTO_PARA_TEMPERATURA = False todo vuelve a como era: el
dialogo solo se abre para preparar e imprimir.
"""

from pathlib import Path

from programa import config
from programa.aewa.aprint_comunicacion import OPCION_RESERVADA, ErrorAprint, i32, texto, u16, u32

PD_ABRIR = 1
PD_CERRAR = 0
JC_SIN_GUARDAR = 0
SIN_TRANSFORMAR = 0
SIN_ESCALAR = 0
ORIGEN_PX = 0
PUNTOS_POR_PULGADA = 72.0
ETIQUETA = "[APRINT] "


def pdf_en_blanco(ancho_mm, alto_mm):
    """Bytes de un PDF de una pagina vacia del tamano dado."""
    ancho_pt = ancho_mm / config.MM_POR_PULGADA * PUNTOS_POR_PULGADA
    alto_pt = alto_mm / config.MM_POR_PULGADA * PUNTOS_POR_PULGADA
    objetos = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {ancho_pt:.3f} {alto_pt:.3f}] "
        "/Resources << >> /Contents 4 0 R >>",
        "<< /Length 0 >>\nstream\n\nendstream",
    ]
    datos = b"%PDF-1.4\n"
    posiciones = []
    for numero, objeto in enumerate(objetos, start=1):
        posiciones.append(len(datos))
        datos += f"{numero} 0 obj\n{objeto}\nendobj\n".encode("ascii")
    inicio_xref = len(datos)
    xref = f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n"
    xref += "".join(f"{p:010d} 00000 n \n" for p in posiciones)
    xref += (f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\n"
             f"startxref\n{inicio_xref}\n%%EOF\n")
    return datos + xref.encode("ascii")


def ruta_pdf_lectura():
    """El PDF en blanco del job de lectura (lo crea si falta). Lanza OSError."""
    ruta = Path(config.RUTA_PDF_LECTURA)
    if not ruta.is_file():
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_bytes(pdf_en_blanco(config.TAMANO_PDF_LECTURA_MM,
                                       config.TAMANO_PDF_LECTURA_MM))
    return ruta


def cerrar_dialogo(cliente, archivo):
    try:
        cliente.comando("pd", u16(PD_CERRAR))
    except (OSError, ErrorAprint) as e:
        archivo.append(f"[APRINT] Cierre del dialogo de impresion: {cliente.describir(e)}")


def reabrir_dialogo(cliente, archivo):
    """Abre el dialogo con el job que tenga la vista. True si se ha abierto."""
    if not config.DIALOGO_ABIERTO_PARA_TEMPERATURA:
        return False
    try:
        cliente.comando("pd", u16(PD_ABRIR))
    except (OSError, ErrorAprint) as e:
        archivo.append(f"[APRINT] Dialogo de impresion para la temperatura no abierto: "
                       f"{cliente.describir(e)}")
        return False
    return True


def cargar_job_lectura(cliente, archivo):
    """Job con el PDF en blanco y dialogo abierto (sin imprimir nada).
    True si el dialogo ha quedado abierto."""
    if not config.DIALOGO_ABIERTO_PARA_TEMPERATURA:
        return False
    try:
        ruta = ruta_pdf_lectura()
    except OSError as e:
        archivo.append(f"[APRINT] No se puede crear el PDF de lectura: {e}")
        return False
    cerrar_dialogo(cliente, archivo)
    try:
        cliente.comando("jc", u16(JC_SIN_GUARDAR))
        cliente.comando("ji", u16(OPCION_RESERVADA) + u16(SIN_TRANSFORMAR) + i32(ORIGEN_PX)
                        + i32(ORIGEN_PX) + u32(SIN_ESCALAR) + u32(SIN_ESCALAR) + texto(ruta))
    except (OSError, ErrorAprint) as e:
        archivo.append(f"[APRINT] No se ha podido cargar el job de lectura: "
                       f"{cliente.describir(e)}")
        return False
    abierto = reabrir_dialogo(cliente, archivo)
    if abierto:
        archivo.append("[APRINT] Job de lectura cargado: dialogo de impresion abierto "
                       "para leer la temperatura")
    return abierto


def al_conectar(cliente):
    """Para Aprint.conectar(al_conectar=...), despues de leer las propiedades.
    Si el job de lectura no queda cargado, el motivo sale tambien en la app."""
    archivo = []
    abierto = cargar_job_lectura(cliente, archivo)
    # Aprint ya pone la etiqueta a las lineas de la conexion
    lineas = [linea.removeprefix(ETIQUETA) for linea in archivo]
    app = [] if abierto or not config.DIALOGO_ABIERTO_PARA_TEMPERATURA else lineas[-1:]
    return app, lineas
