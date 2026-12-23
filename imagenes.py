"""Limpieza de fotos subidas, sin dependencias: comprueba la estructura y quita ubicación GPS, modelo del teléfono, miniaturas,
comentarios y cualquier dato añadido al final del archivo. La imagen no se recomprime; de los metadatos solo queda el giro."""
import struct

MAX_LADO, MAX_PIXELES = 12000, 60_000_000


class ImagenInvalida(ValueError):
    pass


def limpiar(b):
    """(bytes limpios, extensión). ImagenInvalida si no es un JPG, PNG o WEBP completo y razonable."""
    try:
        if b[:3] == b'\xff\xd8\xff':
            return _jpeg(b), '.jpg'
        if b[:8] == b'\x89PNG\r\n\x1a\n':
            return _png(b), '.png'
        if b[:4] == b'RIFF' and b[8:12] == b'WEBP':
            return _webp(b), '.webp'
    except (IndexError, struct.error):
        pass
    raise ImagenInvalida('imagen')


def _medidas(ancho, alto):
    if not (0 < ancho <= MAX_LADO and 0 < alto <= MAX_LADO and ancho * alto <= MAX_PIXELES):
        raise ImagenInvalida('medidas')


def _giro(seg):
    """Orientación (1–8) de un bloque EXIF; 1 si no la trae o no se entiende."""
    if seg[:6] != b'Exif\0\0':
        return 1
    t = seg[6:]
    o = {b'II': '<', b'MM': '>'}.get(t[:2])
    if not o:
        return 1
    try:
        ini = struct.unpack(o + 'I', t[4:8])[0]
        for k in range(struct.unpack(o + 'H', t[ini:ini + 2])[0]):
            e = t[ini + 2 + 12 * k:ini + 14 + 12 * k]
            if struct.unpack(o + 'H', e[:2])[0] == 0x0112:
                v = struct.unpack(o + 'H', e[8:10])[0]
                return v if 1 <= v <= 8 else 1
    except struct.error:
        pass
    return 1


def _jpeg(b):
    sale, i, giro, marco, datos = bytearray(), 2, 1, False, False
    while True:
        if i >= len(b) and datos:                          # sin marca final: se cierra bien
            break
        if b[i] != 0xFF:
            raise ImagenInvalida('jpeg')
        while b[i] == 0xFF:
            i += 1
        m = b[i]; i += 1
        if m == 0xD9:
            break                                          # lo que venga después (vídeo, otra foto) no se guarda
        if m == 0x01 or 0xD0 <= m <= 0xD7:
            continue
        n = struct.unpack('>H', b[i:i + 2])[0]
        seg = b[i + 2:i + n]
        if n < 2 or i + n > len(b):
            raise ImagenInvalida('jpeg')
        if m == 0xE1:
            giro = _giro(seg) if giro == 1 else giro
        elif m in (0xE0, 0xEE) or (m == 0xE2 and seg[:11] == b'ICC_PROFILE') or not (0xE0 <= m <= 0xEF or m == 0xFE):
            sale += bytes((0xFF, m)) + b[i:i + n]
        if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            alto, ancho = struct.unpack('>HH', seg[1:5]); _medidas(ancho, alto); marco = True
        i += n
        if m == 0xDA:
            ini = i
            while True:
                j = b.find(b'\xff', i)
                if j < 0 or j + 1 >= len(b):
                    i = len(b); break
                if b[j + 1] == 0 or 0xD0 <= b[j + 1] <= 0xD7:
                    i = j + 2; continue
                if b[j + 1] == 0xFF:
                    i = j + 1; continue
                i = j; break
            sale += b[ini:i]; datos = datos or i > ini
    if not (marco and datos):
        raise ImagenInvalida('jpeg')
    exif = b''
    if giro != 1:
        t = b'Exif\0\0MM\0*\0\0\0\x08\0\x01' + struct.pack('>HHIHH', 0x0112, 3, 1, giro, 0) + b'\0\0\0\0'
        exif = b'\xff\xe1' + struct.pack('>H', len(t) + 2) + t
    return b'\xff\xd8' + exif + bytes(sale) + b'\xff\xd9'


def _png(b):
    sale, i, datos = bytearray(b[:8]), 8, False
    while True:
        n, tipo = struct.unpack('>I4s', b[i:i + 8])
        fin = i + 12 + n
        if fin > len(b) or (i == 8 and tipo != b'IHDR'):
            raise ImagenInvalida('png')
        if tipo == b'IHDR':
            _medidas(*struct.unpack('>II', b[i + 8:i + 16]))
        datos = datos or tipo == b'IDAT'
        if tipo not in (b'eXIf', b'tEXt', b'zTXt', b'iTXt', b'tIME'):
            sale += b[i:fin]
        i = fin
        if tipo == b'IEND':
            break
    if not datos:
        raise ImagenInvalida('png')
    return bytes(sale)


def _webp(b):
    fin, i, sale, datos = 8 + struct.unpack('<I', b[4:8])[0], 12, bytearray(), False
    if fin > len(b):
        raise ImagenInvalida('webp')
    while i + 8 <= fin:
        tipo, n = struct.unpack('<4sI', b[i:i + 8])
        c = bytearray(b[i:i + 8 + n + (n & 1)])
        if i + 8 + n > fin:
            raise ImagenInvalida('webp')
        d = c[8:]
        if tipo == b'VP8X':
            c[8] &= ~0x0C & 0xFF
            _medidas(1 + int.from_bytes(d[4:7], 'little'), 1 + int.from_bytes(d[7:10], 'little'))
        elif tipo == b'VP8 ':
            _medidas(*(v & 0x3FFF for v in struct.unpack('<HH', d[6:10]))); datos = True
        elif tipo == b'VP8L':
            v = struct.unpack('<I', d[1:5])[0]
            _medidas(1 + (v & 0x3FFF), 1 + (v >> 14 & 0x3FFF)); datos = True
        elif tipo == b'ANMF':
            datos = True
        if tipo not in (b'EXIF', b'XMP '):
            sale += c
        i += len(c)
    if not datos:
        raise ImagenInvalida('webp')
    return b'RIFF' + struct.pack('<I', len(sale) + 4) + b'WEBP' + bytes(sale)
