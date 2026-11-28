"""Numeros, moeda, datas e duracoes no formato pt-BR."""
from datetime import datetime
import re

from markupsafe import Markup


def numero(n):
    return "—" if n is None else f"{int(n):,}".replace(",", ".")


def decimal(x, casas=1):
    return "—" if x is None else f"{x:.{casas}f}".replace(".", ",")


def pct(parte, total):
    return "—" if not total else f"{100 * (parte or 0) / total:.0f}%".replace(".", ",")


def moeda_usd(v):
    if v is None:
        return "—"
    casas = 2 if v == 0 or abs(v) >= 0.01 else 4
    return "US$ " + f"{v:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _data(iso):
    try:
        return datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None


def data_hora(iso):
    d = _data(iso)
    return "—" if d is None else d.strftime("%d/%m/%Y %H:%M")


def duracao(inicio, fim):
    a, b = _data(inicio), _data(fim)
    if a is None or b is None:
        return "—"
    s = max(int((b - a).total_seconds()), 0)
    if s < 60:
        return f"{s} s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m} min {s} s"
    h, m = divmod(m, 60)
    return f"{h} h {m} min"


def pl(n, singular, plural):
    """Devolve `singular` quando `n == 1` (inclusive `1.0`) e `plural` nos demais casos."""
    return singular if n == 1 else plural


FORMAS_TITULO = (
    "AI", "AI Act", "AGC", "AGI", "BTS", "CFTV", "ENDIF", "IA", "IDP", "IFMA", "INSS", "IoT", "LGPD", "LPR", "MJSP", "MRT",
    "OCR", "PL", "PMAM", "PMDF", "PMPR", "RJ", "RN", "SENASP", "SP", "TICs", "UAV", "UFPI", "UFU", "USV",
    "Açailândia", "Amazonas", "Barueri", "Brasil", "Ceará", "Distrito Federal", "Europa", "European", "Janus", "Manaus",
    "Muralha Digital", "Nigerian", "Niterói", "Pará", "Paraná", "Paredão", "Phoenix", "Polícia Civil", "Polícia Militar",
    "Polícias Militares", "Republic of Kazakhstan", "Rio de Janeiro", "Rio Grande do Norte", "Santa Catarina", "São Gonçalo",
    "Scott", "Shoshana Zuboff", "Smart Sampa", "Tracker", "União Europeia", "Universidade Federal de Uberlândia",
)
_FORMAS_PADROES = tuple(
    (re.compile(rf"(?<!\w){re.escape(forma.lower())}(?!\w)"), forma)
    for forma in sorted(FORMAS_TITULO, key=len, reverse=True)
)
_RE_ROMANO = re.compile(r"(?=[IVX])X{0,3}(?:IX|IV|V?I{0,3})")


def titulo_artigo(texto):
    """Converte títulos inteiramente em maiúsculas para caixa de frase, preservando siglas, nomes próprios e códigos."""
    if not isinstance(texto, str) or not texto.isupper():
        return texto
    if any(len(ch.lower()) != 1 for ch in texto):
        return texto
    chars = list(texto.lower())
    for m in re.finditer(r"\w+", texto):
        tok = m.group(0)
        if (any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok)) or _RE_ROMANO.fullmatch(tok):
            chars[m.start():m.end()] = list(tok)
    resultado = "".join(chars)
    for padrao, forma in _FORMAS_PADROES:
        resultado = padrao.sub(lambda _, f=forma: f, resultado)
    for i, ch in enumerate(resultado):
        if ch.isalpha():
            if ch.islower():
                resultado = resultado[:i] + ch.upper() + resultado[i + 1:]
            break
    return resultado


def titulo_artigo_html(texto):
    """Formata o título em caixa de frase para HTML, preservando o original no atributo `title` quando muda."""
    if not texto:
        return Markup("")
    exibido = titulo_artigo(texto)
    if exibido == texto:
        return Markup("{}").format(texto)
    return Markup('<span title="{}">{}</span>').format(texto, exibido)
