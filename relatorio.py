"""
Relatórios em HTML, PDF e Word (.docx) a partir da mesma descrição de conteúdo.

Cada análise monta um `Relatorio` (título, subtítulo, cartões de destaque e uma
lista de blocos) e chama `salvar_html`, `salvar_pdf` e `salvar_docx`. Os três
formatos têm sempre o mesmo conteúdo, na mesma ordem e com o mesmo visual de
cartões:

- no HTML os gráficos aparecem como imagens e o mapa interativo num iframe;
- no PDF e no Word (A4 retrato) os gráficos são os mesmos PNGs estáticos, o
  mapa interativo vira um aviso com o caminho do arquivo, e blocos lado a lado
  (`Colunas`) ficam um embaixo do outro. No Word os cartões são tabelas de uma
  célula, e o documento continua editável.

Convenção de texto: campos chamados `titulo`, `valor`, `legenda` e as células de
`Tabela` são texto puro (são escapados aqui). Os demais (`detalhe`, `rodape`,
`paragrafos`, `itens`, `nota`, `descricao`) aceitam a marcação que o HTML e o
reportlab entendem igual: <b>, <i>, <br/> e entidades como &amp;.
"""
from __future__ import annotations

import html
import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

# ----------------------------------------------------------------------------
# Descrição do conteúdo
# ----------------------------------------------------------------------------


@dataclass
class Destaque:
    """Cartão do topo: um número grande e, opcionalmente, um segundo número e um rodapé."""
    titulo: str
    valor: str
    detalhe: str = ""
    valor2: str = ""
    detalhe2: str = ""
    rodape: str = ""


@dataclass
class Caixa:
    titulo: str
    paragrafos: list[str] = field(default_factory=list)
    itens: list[str] = field(default_factory=list)
    nota: str = ""                     # último item da lista, em cinza


@dataclass
class Tabela:
    titulo: str
    cabecalho: list[str]
    linhas: list[list[str]]
    descricao: str = ""
    texto: int = 1                     # quantas colunas iniciais são texto (à esquerda); o resto é número

    def a_esquerda(self, j: int) -> bool:
        return j < self.texto


@dataclass
class Figura:
    arquivo: Path
    titulo: str
    legenda: str
    grande: bool = False               # no PDF, ocupa a largura toda mesmo que fique sozinho na página


@dataclass
class Mapa:
    arquivo: Path
    titulo: str
    descricao: str                     # texto do HTML (mapa interativo embutido)
    descricao_pdf: str                 # texto do PDF (onde encontrar o mapa)


@dataclass
class Colunas:
    """Blocos lado a lado no HTML; no PDF, um embaixo do outro."""
    blocos: list


@dataclass
class Relatorio:
    titulo: str
    subtitulo: str
    destaques: list[Destaque]
    blocos: list
    pdf: Path | None = None            # se informados, o HTML ganha links para o PDF e o Word
    docx: Path | None = None


# Paleta (a mesma do HTML e dos gráficos)
COR_PAGINA = "#f9f9f7"
COR_CARTAO = "#fcfcfb"
COR_TINTA = "#0b0b0b"
COR_TINTA2 = "#52514e"
COR_SUAVE = "#898781"
COR_BORDA = "#e0dfda"
COR_GRADE = "#e1e0d9"
COR_LINK = "#256abf"


def _esc(texto) -> str:
    return html.escape(str(texto), quote=False)


def _relativo(arquivo: Path, base: Path) -> str:
    """Link relativo; se estiverem em discos diferentes (Windows), usa o endereço file:// absoluto."""
    try:
        return os.path.relpath(Path(arquivo).resolve(), Path(base).resolve()).replace("\\", "/")
    except ValueError:
        return Path(arquivo).resolve().as_uri()


# ----------------------------------------------------------------------------
# HTML
# ----------------------------------------------------------------------------
CSS = """
 :root { color-scheme: light; --s:#fcfcfb; --p:#f9f9f7; --i:#0b0b0b; --i2:#52514e; --m:#898781; --b:rgba(11,11,11,.10); --g:#e1e0d9; }
 body { margin:0; background:var(--p); color:var(--i); font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif; }
 main { max-width:1180px; margin:0 auto; padding:32px 20px 64px; }
 h1 { font-size:26px; margin:0 0 4px; } h2 { font-size:18px; margin:0 0 6px; } h3 { margin:0; font-size:14px; color:var(--i2); font-weight:600; }
 .sub { color:var(--i2); margin:0 0 24px; }
 .tiles { display:grid; grid-template-columns:repeat(auto-fit,minmax(240px,1fr)); gap:16px; margin-bottom:24px; }
 .tile, figure, .box { background:var(--s); border-radius:12px; box-shadow:0 0 0 1px var(--b); padding:18px 20px; margin:0 0 20px; }
 .tiles .tile { margin:0; }
 .tile p { margin:0; color:var(--i2); font-size:13px; }
 .tile .big { font-size:28px; font-weight:650; color:var(--i); margin:6px 0 2px; }
 .tile .mid { font-size:22px; font-weight:600; color:var(--i); margin:12px 0 2px; }
 .tile .small { margin-top:12px; }
 figure p, .box p { color:var(--i2); margin:0 0 12px; }
 img { width:100%; height:auto; display:block; }
 iframe { width:100%; height:640px; border:0; border-radius:8px; }
 .duas { display:grid; grid-template-columns:repeat(auto-fit,minmax(420px,1fr)); gap:20px; }
 table { border-collapse:collapse; width:100%; font-size:14px; }
 th, td { text-align:right; padding:6px 8px; border-bottom:1px solid var(--g); font-variant-numeric:tabular-nums; }
 th.e, td.e { text-align:left; } th { color:var(--i2); font-weight:600; }
 ul { margin:6px 0 0; padding-left:20px; } li { margin:4px 0; } .nota { color:var(--m); font-size:13px; }
 a { color:#256abf; }
"""


def _html_destaque(d: Destaque) -> str:
    partes = [f"<h3>{_esc(d.titulo)}</h3>", f'<p class="big">{_esc(d.valor)}</p>']
    if d.detalhe:
        partes.append(f"<p>{d.detalhe}</p>")
    if d.valor2:
        partes.append(f'<p class="mid">{_esc(d.valor2)}</p>')
    if d.detalhe2:
        partes.append(f"<p>{d.detalhe2}</p>")
    if d.rodape:
        partes.append(f'<p class="small">{d.rodape}</p>')
    return f'<div class="tile">{"".join(partes)}</div>'


def _html_bloco(b, base: Path) -> str:
    if isinstance(b, Caixa):
        corpo = "".join(f"<p>{p}</p>" for p in b.paragrafos)
        itens = [f"<li>{i}</li>" for i in b.itens] + ([f'<li class="nota">{b.nota}</li>'] if b.nota else [])
        if itens:
            corpo += f"<ul>{''.join(itens)}</ul>"
        return f'<div class="box"><h2>{_esc(b.titulo)}</h2>{corpo}</div>'
    if isinstance(b, Tabela):
        cls = lambda j: ' class="e"' if b.a_esquerda(j) else ""
        cab = "".join(f"<th{cls(j)}>{_esc(c)}</th>" for j, c in enumerate(b.cabecalho))
        linhas = "".join("<tr>" + "".join(f"<td{cls(j)}>{_esc(c)}</td>" for j, c in enumerate(l)) + "</tr>"
                         for l in b.linhas)
        desc = f"<p>{b.descricao}</p>" if b.descricao else ""
        return f'<div class="box"><h2>{_esc(b.titulo)}</h2>{desc}<table><tr>{cab}</tr>{linhas}</table></div>'
    if isinstance(b, Figura):
        src = _relativo(b.arquivo, base)
        return (f'<figure><h2>{_esc(b.titulo)}</h2><p>{_esc(b.legenda)}</p>'
                f'<a href="{src}"><img src="{src}" alt="{_esc(b.titulo)}"></a></figure>')
    if isinstance(b, Mapa):
        src = _relativo(b.arquivo, base)
        return (f'<figure><h2>{_esc(b.titulo)}</h2><p>{b.descricao} <a href="{src}">Abrir em tela cheia</a>.</p>'
                f'<iframe src="{src}" title="{_esc(b.titulo)}"></iframe></figure>')
    if isinstance(b, Colunas):
        return f'<div class="duas">{"".join(_html_bloco(x, base) for x in b.blocos)}</div>'
    raise TypeError(f"bloco desconhecido: {type(b).__name__}")


def salvar_html(rel: Relatorio, destino: Path) -> None:
    base = Path(destino).parent
    links = []
    if rel.pdf is not None:
        links.append(f'<a href="{_relativo(rel.pdf, base)}">Versão em PDF</a>')
    if rel.docx is not None:
        links.append(f'<a href="{_relativo(rel.docx, base)}">Versão em Word</a>')
    link_pdf = f" {' · '.join(links)}." if links else ""
    pagina = f"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(rel.titulo)}</title>
<style>{CSS}</style></head><body><main>
<h1>{_esc(rel.titulo)}</h1>
<p class="sub">{rel.subtitulo}{link_pdf}</p>
<div class="tiles">{"".join(_html_destaque(d) for d in rel.destaques)}</div>
{"".join(_html_bloco(b, base) for b in rel.blocos)}
</main></body></html>"""
    Path(destino).write_text(pagina, encoding="utf-8")


# ----------------------------------------------------------------------------
# PDF (reportlab)
# ----------------------------------------------------------------------------
def salvar_pdf(rel: Relatorio, destino: Path) -> None:
    """A4 retrato, com o mesmo visual de cartões do HTML e rodapé com número de página."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import (BaseDocTemplate, Flowable, Frame, Image, PageTemplate, Paragraph,
                                    Spacer, Table, TableStyle)

    fonte = _registrar_fontes()
    margem, margem_inf = 15 * mm, 18 * mm
    largura = A4[0] - 2 * margem
    altura_util = A4[1] - margem - margem_inf
    c = colors.HexColor

    def estilo(nome, tamanho, cor=COR_TINTA, negrito=False, alinhamento=TA_LEFT, antes=0, depois=0, entrelinha=1.3):
        return ParagraphStyle(nome, fontName=f"{fonte}-B" if negrito else fonte, fontSize=tamanho,
                              leading=tamanho * entrelinha, textColor=c(cor), alignment=alinhamento,
                              spaceBefore=antes, spaceAfter=depois)

    s = {
        "h1": estilo("h1", 19, negrito=True, entrelinha=1.2),
        "sub": estilo("sub", 9.5, COR_TINTA2),
        "h2": estilo("h2", 12.5, negrito=True, entrelinha=1.25),
        "h3": estilo("h3", 9.5, COR_TINTA2, negrito=True),
        "texto": estilo("texto", 9, COR_TINTA2),
        "item": estilo("item", 9, COR_TINTA),
        "nota": estilo("nota", 8.2, COR_SUAVE),
        "grande": estilo("grande", 19, negrito=True, entrelinha=1.2),
        "medio": estilo("medio", 14.5, negrito=True, entrelinha=1.2),
        "pequeno": estilo("pequeno", 8.2, COR_TINTA2),
        "cab_e": estilo("cab_e", 8.2, COR_TINTA2, negrito=True),
        "cab_d": estilo("cab_d", 8.2, COR_TINTA2, negrito=True, alinhamento=TA_RIGHT),
        "cel_e": estilo("cel_e", 8.4),
        "cel_d": estilo("cel_d", 8.4, alinhamento=TA_RIGHT),
    }

    class Cartao(Flowable):
        """Fundo claro com cantos arredondados e contorno fino, como os cartões do HTML."""

        def __init__(self, conteudo, pad_v=11, pad_h=13, espaco=4):
            super().__init__()
            self.conteudo, self.pad_v, self.pad_h, self.espaco = conteudo, pad_v, pad_h, espaco
            self.altura_min = 0

        def wrap(self, disp_l, disp_a):
            self.largura = disp_l
            interna = disp_l - 2 * self.pad_h
            self._alturas = [f.wrap(interna, 10_000)[1] for f in self.conteudo]
            total = sum(self._alturas) + self.espaco * max(len(self.conteudo) - 1, 0) + 2 * self.pad_v
            self.altura = max(total, self.altura_min)
            return self.largura, self.altura

        def split(self, disp_l, disp_a):
            # maior que uma página inteira: solta o conteúdo sem moldura para poder quebrar
            self.wrap(disp_l, disp_a)
            return list(self.conteudo) if self.altura > altura_util else []

        def draw(self):
            tela = self.canv
            tela.saveState()
            tela.setFillColor(c(COR_CARTAO))
            tela.setStrokeColor(c(COR_BORDA))
            tela.setLineWidth(0.7)
            tela.roundRect(0, 0, self.largura, self.altura, 7, stroke=1, fill=1)
            tela.restoreState()
            y = self.altura - self.pad_v
            for f, h in zip(self.conteudo, self._alturas):
                y -= h
                f.drawOn(tela, self.pad_h, y)
                y -= self.espaco

    s["item_lista"] = ParagraphStyle("item_lista", parent=s["item"], leftIndent=10, bulletIndent=1, spaceAfter=1.5)
    s["nota_lista"] = ParagraphStyle("nota_lista", parent=s["nota"], leftIndent=10)

    def lista(itens, nota):
        saida = [Paragraph(i, s["item_lista"], bulletText="•") for i in itens]
        if nota:
            saida.append(Paragraph(nota, s["nota_lista"]))
        return saida

    def tabela(t: Tabela, disponivel):
        n = len(t.cabecalho)
        puro = lambda x: re.sub(r"<[^>]+>", "", str(x))
        tamanhos = []
        for j in range(n):
            maior = max([len(puro(t.cabecalho[j])) * 0.75] + [len(puro(l[j])) for l in t.linhas])
            tamanhos.append(min(max(maior, 6), 30))
        larguras = [disponivel * x / sum(tamanhos) for x in tamanhos]
        dados = [[Paragraph(_esc(h), s["cab_e" if t.a_esquerda(j) else "cab_d"]) for j, h in enumerate(t.cabecalho)]]
        dados += [[Paragraph(_esc(v), s["cel_e" if t.a_esquerda(j) else "cel_d"]) for j, v in enumerate(l)]
                  for l in t.linhas]
        tb = Table(dados, colWidths=larguras, repeatRows=1)
        tb.setStyle(TableStyle([
            ("LINEBELOW", (0, 0), (-1, -1), 0.6, c(COR_GRADE)),
            ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
            ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
            ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]))
        return tb

    def figura(arquivo: Path, disponivel, altura_max):
        w, h = ImageReader(str(arquivo)).getSize()
        escala = min(disponivel / w, altura_max / h)
        img = Image(str(arquivo), width=w * escala, height=h * escala)
        img.hAlign = "CENTER"
        return img

    interna = largura - 2 * 13

    def blocos_pdf(b) -> list:
        if isinstance(b, Colunas):
            return [x for sub in b.blocos for x in blocos_pdf(sub)]
        if isinstance(b, Caixa):
            conteudo = [Paragraph(_esc(b.titulo), s["h2"])]
            conteudo += [Paragraph(p, s["texto"]) for p in b.paragrafos]
            conteudo += lista(b.itens, b.nota)
        elif isinstance(b, Tabela):
            conteudo = [Paragraph(_esc(b.titulo), s["h2"])]
            if b.descricao:
                conteudo.append(Paragraph(b.descricao, s["texto"]))
            conteudo.append(tabela(b, interna))
        elif isinstance(b, Figura):
            # altura máxima pensada para caberem dois gráficos por página (exceto os marcados como grandes)
            altura_max = altura_util - 100 if b.grande else (altura_util - 9) / 2 - 82
            conteudo = [Paragraph(_esc(b.titulo), s["h2"]), Paragraph(_esc(b.legenda), s["texto"]),
                        Spacer(1, 2), figura(b.arquivo, interna, altura_max)]
        elif isinstance(b, Mapa):
            conteudo = [Paragraph(_esc(b.titulo), s["h2"]), Paragraph(b.descricao_pdf, s["texto"])]
        else:
            raise TypeError(f"bloco desconhecido: {type(b).__name__}")
        return [Cartao(conteudo), Spacer(1, 9)]

    def grade_destaques(destaques: list[Destaque]):
        ncol = len(destaques) if len(destaques) <= 3 else 2
        vao = 8
        w = (largura - vao * (ncol - 1)) / ncol
        cartoes = []
        for d in destaques:
            conteudo = [Paragraph(_esc(d.titulo), s["h3"]), Paragraph(_esc(d.valor), s["grande"])]
            if d.detalhe:
                conteudo.append(Paragraph(d.detalhe, s["pequeno"]))
            if d.valor2:
                conteudo += [Spacer(1, 3), Paragraph(_esc(d.valor2), s["medio"])]
            if d.detalhe2:
                conteudo.append(Paragraph(d.detalhe2, s["pequeno"]))
            if d.rodape:
                conteudo += [Spacer(1, 3), Paragraph(d.rodape, s["pequeno"])]
            cartoes.append(Cartao(conteudo, espaco=2))
        linhas = [cartoes[i:i + ncol] for i in range(0, len(cartoes), ncol)]
        dados = []
        for linha in linhas:
            alto = max(cd.wrap(w, 10_000)[1] for cd in linha)
            for cd in linha:
                cd.altura_min = alto
            celulas = []
            for k in range(ncol):
                celulas.append(linha[k] if k < len(linha) else "")
                if k < ncol - 1:
                    celulas.append("")
            dados.append(celulas)
        larguras = [w if k % 2 == 0 else vao for k in range(2 * ncol - 1)]
        tb = Table(dados, colWidths=larguras)
        tb.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), vao),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        return tb

    historia = [Paragraph(_esc(rel.titulo), s["h1"]), Spacer(1, 3), Paragraph(rel.subtitulo, s["sub"]),
                Spacer(1, 12), grade_destaques(rel.destaques), Spacer(1, 4)]
    for b in rel.blocos:
        historia += blocos_pdf(b)
    while historia and isinstance(historia[-1], Spacer):  # espaço depois do último cartão abriria página em branco
        historia.pop()

    rodape = f"{rel.titulo}  ·  gerado em {date.today():%d/%m/%Y}"

    class CanvasNumerado(Canvas):
        """Adia o desenho das páginas para saber o total e escrever 'página X de Y'."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._paginas = []

        def showPage(self):
            self._paginas.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._paginas)
            for estado in self._paginas:
                self.__dict__.update(estado)
                self.saveState()
                self.setFont(fonte, 7.5)
                self.setFillColor(c(COR_SUAVE))
                self.drawString(margem, 9 * mm, rodape)
                self.drawRightString(A4[0] - margem, 9 * mm, f"página {self._pageNumber} de {total}")
                self.restoreState()
                super().showPage()
            super().save()

    def fundo(tela, _doc):
        tela.saveState()
        tela.setFillColor(c(COR_PAGINA))
        tela.rect(0, 0, A4[0], A4[1], stroke=0, fill=1)
        tela.restoreState()

    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    doc = BaseDocTemplate(str(destino), pagesize=A4, leftMargin=margem, rightMargin=margem, topMargin=margem,
                          bottomMargin=margem_inf, title=rel.titulo, subject=re.sub(r"<[^>]+>", "", rel.subtitulo))
    quadro = Frame(margem, margem_inf, largura, altura_util, id="corpo",
                   leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id="pagina", frames=[quadro], onPage=fundo)])
    doc.build(historia, canvasmaker=CanvasNumerado)


# ----------------------------------------------------------------------------
# Word (.docx)
# ----------------------------------------------------------------------------
class _Marcacao:
    """Converte a marcação permitida (<b>, <i>, <br/>, entidades) em pedaços (texto, negrito, itálico)."""

    def __init__(self, texto: str):
        from html.parser import HTMLParser

        pedacos: list[tuple[str, bool, bool]] = []
        estado = {"b": 0, "i": 0}

        class Leitor(HTMLParser):
            def handle_starttag(self, tag, attrs):
                if tag in ("b", "strong"):
                    estado["b"] += 1
                elif tag in ("i", "em"):
                    estado["i"] += 1
                elif tag == "br":
                    pedacos.append(("\n", False, False))

            def handle_endtag(self, tag):
                if tag in ("b", "strong"):
                    estado["b"] = max(estado["b"] - 1, 0)
                elif tag in ("i", "em"):
                    estado["i"] = max(estado["i"] - 1, 0)

            def handle_data(self, data):
                pedacos.append((data, estado["b"] > 0, estado["i"] > 0))

        leitor = Leitor(convert_charrefs=True)
        leitor.feed(texto)
        leitor.close()
        self.pedacos = pedacos


def salvar_docx(rel: Relatorio, destino: Path) -> None:
    """A4 retrato, mesmo conteúdo e ordem do HTML/PDF. Cartões = tabelas de uma célula com fundo e contorno
    claros; destaques numa grade com espaço entre as células; listas com o estilo de lista do Word;
    rodapé com 'página X de Y'."""
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Emu, Pt, RGBColor
    from PIL import Image as PILImage

    fonte = "Segoe UI"
    rgb = lambda h: RGBColor.from_string(h.lstrip("#").upper())

    doc = Document()
    secao = doc.sections[0]
    secao.page_width, secao.page_height = Cm(21), Cm(29.7)
    secao.left_margin = secao.right_margin = Cm(1.8)
    secao.top_margin, secao.bottom_margin = Cm(1.6), Cm(1.8)
    secao.footer_distance = Cm(0.8)
    largura = secao.page_width - secao.left_margin - secao.right_margin
    altura_util = secao.page_height - secao.top_margin - secao.bottom_margin
    margem_cartao = Cm(0.38)
    interna = largura - 2 * margem_cartao

    # ---- estilos ----
    def definir_fonte(rpr_dono, nome):
        """Fonte fixa (remove as referências ao tema, que senão ganham da fonte escolhida)."""
        rpr = rpr_dono.get_or_add_rPr()
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is None:
            rfonts = OxmlElement("w:rFonts")
            rpr.insert(0, rfonts)
        for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            rfonts.attrib.pop(qn(attr), None)
        for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
            rfonts.set(qn(attr), nome)

    def sem_cor_de_tema(rpr_dono):
        cor = rpr_dono.get_or_add_rPr().find(qn("w:color"))
        if cor is not None:
            for attr in ("w:themeColor", "w:themeShade", "w:themeTint"):
                cor.attrib.pop(qn(attr), None)

    normal = doc.styles["Normal"]
    definir_fonte(normal.element, fonte)
    normal.font.size = Pt(10)
    normal.font.color.rgb = rgb(COR_TINTA)
    normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.space_after = Pt(3)
    normal.paragraph_format.line_spacing = 1.15
    for nome, tamanho, antes, depois in (("Heading 1", 20, 0, 2), ("Heading 2", 13, 0, 3)):
        st = doc.styles[nome]
        definir_fonte(st.element, fonte)
        st.font.size, st.font.bold, st.font.italic = Pt(tamanho), True, False
        st.font.color.rgb = rgb(COR_TINTA)
        sem_cor_de_tema(st.element)
        pf = st.paragraph_format
        pf.space_before, pf.space_after, pf.keep_with_next = Pt(antes), Pt(depois), True
    lista_estilo = doc.styles["List Bullet"]
    definir_fonte(lista_estilo.element, fonte)
    lista_estilo.font.size = Pt(10)
    lista_estilo.paragraph_format.space_after = Pt(2)

    # ---- utilidades de XML ----
    # O Word recusa o arquivo se os filhos de tblPr/tcPr estiverem fora da ordem do esquema OOXML.
    ordem = {
        "w:tblPr": ["w:tblStyle", "w:tblpPr", "w:tblOverlap", "w:bidiVisual", "w:tblStyleRowBandSize",
                    "w:tblStyleColBandSize", "w:tblW", "w:jc", "w:tblCellSpacing", "w:tblInd", "w:tblBorders",
                    "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook", "w:tblCaption", "w:tblDescription"],
        "w:tcPr": ["w:cnfStyle", "w:tcW", "w:gridSpan", "w:hMerge", "w:vMerge", "w:tcBorders", "w:shd",
                   "w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark"],
    }

    def elemento(tag, **attrs):
        el = OxmlElement(tag)
        for k, v in attrs.items():
            el.set(qn(f"w:{k}"), str(v))
        return el

    def inserir(pai, filho, sequencia):
        """Insere `filho` em `pai` respeitando a ordem do esquema (substitui um existente de mesmo nome)."""
        tag = filho.tag
        for antigo in pai.findall(tag):
            pai.remove(antigo)
        tags = [qn(t) for t in sequencia]
        pos = tags.index(tag)
        for i, atual in enumerate(pai):
            if atual.tag in tags and tags.index(atual.tag) > pos:
                pai.insert(i, filho)
                return
        pai.append(filho)

    def bordas(lados: dict, tag):
        """lados: {'top': (cor, espessura em oitavos de pt) ou None para sem borda}."""
        caixa = OxmlElement(tag)
        for lado in ("top", "left", "bottom", "right", "insideH", "insideV"):
            if lado in lados:
                v = lados[lado]
                caixa.append(elemento(f"w:{lado}", val="nil") if v is None else
                             elemento(f"w:{lado}", val="single", sz=v[1], space=0, color=v[0].lstrip("#").upper()))
        return caixa

    def margens(tag, topo, lados):
        mar = OxmlElement(tag)
        for lado, v in (("top", topo), ("left", lados), ("bottom", topo), ("right", lados)):
            mar.append(elemento(f"w:{lado}", w=int(v), type="dxa"))
        return mar

    def tbl_pr(tabela, filho):
        inserir(tabela._tbl.tblPr, filho, ordem["w:tblPr"])

    def largura_tabela(tabela, emu):
        tbl_pr(tabela, elemento("w:tblW", w=int(Emu(emu).twips), type="dxa"))

    def nao_quebrar(linha):
        linha._tr.get_or_add_trPr().append(elemento("w:cantSplit"))

    def estilizar_cartao(celula):
        tc_pr = celula._tc.get_or_add_tcPr()
        seq = ordem["w:tcPr"]
        inserir(tc_pr, bordas({l: (COR_BORDA, 6) for l in ("top", "left", "bottom", "right")}, "w:tcBorders"), seq)
        inserir(tc_pr, elemento("w:shd", val="clear", color="auto", fill=COR_CARTAO.lstrip("#").upper()), seq)
        inserir(tc_pr, margens("w:tcMar", Emu(margem_cartao).twips * 0.75, Emu(margem_cartao).twips), seq)

    sem_bordas = {l: None for l in ("top", "left", "bottom", "right", "insideH", "insideV")}

    def texto(par, marcacao: str, tamanho=None, cor=None, negrito=False, plano=False):
        """Acrescenta texto ao parágrafo. plano=True: texto puro, sem interpretar marcação."""
        pedacos = [(marcacao, False, False)] if plano else _Marcacao(marcacao).pedacos
        for conteudo, b, i in pedacos:
            if conteudo == "\n":
                par.add_run().add_break()
                continue
            r = par.add_run(conteudo)
            r.bold = True if (b or negrito) else None
            r.italic = True if i else None
            if tamanho:
                r.font.size = Pt(tamanho)
            if cor:
                r.font.color.rgb = rgb(cor)
        return par

    class Celula:
        """Escreve parágrafos numa célula reaproveitando o parágrafo vazio que toda célula já traz."""

        def __init__(self, celula):
            self.celula, self.usada = celula, False

        def par(self, estilo=None, depois=3):
            if not self.usada:
                p, self.usada = self.celula.paragraphs[0], True
                if estilo:
                    p.style = doc.styles[estilo]
            else:
                p = self.celula.add_paragraph(style=estilo)
            p.paragraph_format.space_after = Pt(depois)
            return p

    def cartao():
        t = doc.add_table(rows=1, cols=1)
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        t.autofit = False
        largura_tabela(t, largura)
        tbl_pr(t, bordas(sem_bordas, "w:tblBorders"))
        celula = t.cell(0, 0)
        celula.width = largura
        estilizar_cartao(celula)
        nao_quebrar(t.rows[0])
        return Celula(celula)

    def espaco(pontos=7):
        """Parágrafo entre cartões (sem ele o Word funde tabelas consecutivas)."""
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.line_spacing = Pt(pontos)
        r = p.add_run()
        r.font.size = Pt(2)

    def titulo_cartao(cel: Celula, titulo: str):
        texto(cel.par("Heading 2"), titulo, plano=True)

    def tabela_docx(cel: Celula, t: Tabela):
        n = len(t.cabecalho)
        puro = lambda x: re.sub(r"<[^>]+>", "", str(x))
        tamanhos = []
        for j in range(n):
            maior = max([len(puro(t.cabecalho[j])) * 0.75] + [len(puro(l[j])) for l in t.linhas])
            tamanhos.append(min(max(maior, 6), 30))
        larguras = [int(interna * x / sum(tamanhos)) for x in tamanhos]
        tb = cel.celula.add_table(rows=1 + len(t.linhas), cols=n)
        tb.autofit = False
        largura_tabela(tb, sum(larguras))
        tbl_pr(tb, bordas({"top": None, "left": None, "right": None, "insideV": None,
                           "bottom": (COR_GRADE, 4), "insideH": (COR_GRADE, 4)}, "w:tblBorders"))
        tbl_pr(tb, margens("w:tblCellMar", 45, 70))
        tb.rows[0]._tr.get_or_add_trPr().append(elemento("w:tblHeader"))   # repete o cabeçalho se quebrar página
        for i, valores in enumerate([t.cabecalho] + t.linhas):
            for j, v in enumerate(valores):
                c = tb.cell(i, j)
                c.width = larguras[j]
                p = c.paragraphs[0]
                p.paragraph_format.space_after = Pt(0)
                p.alignment = WD_ALIGN_PARAGRAPH.LEFT if t.a_esquerda(j) else WD_ALIGN_PARAGRAPH.RIGHT
                texto(p, str(v), tamanho=8.5, cor=COR_TINTA2 if i == 0 else COR_TINTA, negrito=(i == 0), plano=True)
        # o Word exige um parágrafo depois da tabela dentro da célula: deixa-o mínimo
        final = cel.celula.paragraphs[-1]
        final.paragraph_format.space_after = Pt(0)
        final.paragraph_format.line_spacing = Pt(2)

    def imagem(cel: Celula, arquivo: Path, altura_max):
        w, h = PILImage.open(arquivo).size
        escala = min(interna / w, altura_max / h)
        p = cel.par(depois=0)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.add_run().add_picture(str(arquivo), width=Emu(int(w * escala)), height=Emu(int(h * escala)))

    def bloco(b):
        if isinstance(b, Colunas):
            for sub in b.blocos:
                bloco(sub)
            return
        cel = cartao()
        if isinstance(b, Caixa):
            titulo_cartao(cel, b.titulo)
            for p in b.paragrafos:
                texto(cel.par(), p, cor=COR_TINTA2)
            for item in b.itens:
                texto(cel.par("List Bullet", depois=2), item)
            if b.nota:
                p = texto(cel.par(depois=0), b.nota, tamanho=8.5, cor=COR_SUAVE)
                p.paragraph_format.left_indent = Cm(0.63)
        elif isinstance(b, Tabela):
            titulo_cartao(cel, b.titulo)
            if b.descricao:
                texto(cel.par(), b.descricao, cor=COR_TINTA2)
            tabela_docx(cel, b)
        elif isinstance(b, Figura):
            titulo_cartao(cel, b.titulo)
            p = texto(cel.par(depois=4), b.legenda, cor=COR_TINTA2, plano=True)
            p.paragraph_format.keep_with_next = True
            # mesma lógica do PDF: dois gráficos por página, exceto os marcados como grandes
            imagem(cel, b.arquivo, altura_util - Cm(3.2) if b.grande else (altura_util - Cm(0.6)) / 2 - Cm(3.4))
        elif isinstance(b, Mapa):
            titulo_cartao(cel, b.titulo)
            texto(cel.par(depois=0), b.descricao_pdf, cor=COR_TINTA2)
        else:
            raise TypeError(f"bloco desconhecido: {type(b).__name__}")
        espaco()

    def grade_destaques(destaques: list[Destaque]):
        ncol = len(destaques) if len(destaques) <= 3 else 2
        nlin = -(-len(destaques) // ncol)
        vao = 120                                                   # espaço entre cartões, em twips
        t = doc.add_table(rows=nlin, cols=ncol)
        t.autofit = False
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        largura_tabela(t, largura)
        tbl_pr(t, elemento("w:tblCellSpacing", w=vao // 2, type="dxa"))
        tbl_pr(t, bordas(sem_bordas, "w:tblBorders"))
        w_col = int(largura / ncol)
        for k, d in enumerate(destaques):
            celula = t.cell(k // ncol, k % ncol)
            celula.width = w_col
            estilizar_cartao(celula)
            cel = Celula(celula)
            texto(cel.par(depois=1), d.titulo, tamanho=9, cor=COR_TINTA2, negrito=True, plano=True)
            texto(cel.par(depois=1), d.valor, tamanho=19, negrito=True, plano=True)
            if d.detalhe:
                texto(cel.par(depois=2), d.detalhe, tamanho=8.5, cor=COR_TINTA2)
            if d.valor2:
                p = texto(cel.par(depois=1), d.valor2, tamanho=14, negrito=True, plano=True)
                p.paragraph_format.space_before = Pt(5)
            if d.detalhe2:
                texto(cel.par(depois=2), d.detalhe2, tamanho=8.5, cor=COR_TINTA2)
            if d.rodape:
                p = texto(cel.par(depois=0), d.rodape, tamanho=8.5, cor=COR_TINTA2)
                p.paragraph_format.space_before = Pt(5)
        for k in range(len(destaques), nlin * ncol):               # células sobrando ficam invisíveis
            t.cell(k // ncol, k % ncol).width = w_col
        for linha in t.rows:
            nao_quebrar(linha)
        espaco(10)

    def campo(par, codigo, tamanho, cor):
        """Campo do Word (PAGE, NUMPAGES), atualizado ao abrir/imprimir."""
        for parte in ("begin", codigo, "separate", "1", "end"):
            r = par.add_run()
            r.font.size, r.font.color.rgb = Pt(tamanho), rgb(cor)
            if parte in ("begin", "separate", "end"):
                r._r.append(elemento("w:fldChar", fldCharType=parte))
            elif parte == codigo:
                instr = OxmlElement("w:instrText")
                instr.set(qn("xml:space"), "preserve")
                instr.text = f" {codigo} "
                r._r.append(instr)
            else:
                r.text = parte

    # ---- conteúdo ----
    primeiro = doc.paragraphs[0] if doc.paragraphs else doc.add_paragraph()
    primeiro.style = doc.styles["Heading 1"]
    texto(primeiro, rel.titulo, plano=True)
    sub = texto(doc.add_paragraph(), rel.subtitulo, tamanho=9.5, cor=COR_TINTA2)
    sub.paragraph_format.space_after = Pt(10)
    grade_destaques(rel.destaques)
    for b in rel.blocos:
        bloco(b)
    # o último parágrafo de espaço vira o fim do documento: deixa-o sem altura para não abrir página em branco
    ultimo = doc.paragraphs[-1]
    ultimo.paragraph_format.line_spacing = Pt(1)

    rodape = secao.footer.paragraphs[0]
    texto(rodape, f"{rel.titulo}  ·  gerado em {date.today():%d/%m/%Y}", tamanho=7.5, cor=COR_SUAVE, plano=True)
    # tab posicional: alinha "página X de Y" à margem direita sem depender das paradas de tab do estilo
    rodape.add_run()._r.append(elemento("w:ptab", relativeTo="margin", alignment="right", leader="none"))
    texto(rodape, "página ", tamanho=7.5, cor=COR_SUAVE, plano=True)
    campo(rodape, "PAGE", 7.5, COR_SUAVE)
    texto(rodape, " de ", tamanho=7.5, cor=COR_SUAVE, plano=True)
    campo(rodape, "NUMPAGES", 7.5, COR_SUAVE)

    props = doc.core_properties
    props.title = rel.titulo
    props.subject = re.sub(r"<[^>]+>", "", rel.subtitulo)
    props.author = ""
    props.last_modified_by = ""
    props.comments = ""
    props.created = props.modified = __import__("datetime").datetime.now()

    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(destino))


def _registrar_fontes() -> str:
    """Segoe UI (a mesma dos gráficos no Windows) ou, na falta dela, a DejaVu Sans que vem com o matplotlib.
    Fontes TrueType são necessárias para acentos e símbolos como ρ, →, ≥ e −."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.pdfmetrics import registerFontFamily
    from reportlab.pdfbase.ttfonts import TTFont

    nome = "Relatorio"
    if nome in pdfmetrics.getRegisteredFontNames():
        return nome
    import matplotlib
    opcoes = [
        (Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
         ("segoeui.ttf", "segoeuib.ttf", "segoeuii.ttf", "segoeuiz.ttf")),
        (Path(matplotlib.get_data_path()) / "fonts" / "ttf",
         ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans-Oblique.ttf", "DejaVuSans-BoldOblique.ttf")),
    ]
    for pasta, arquivos in opcoes:
        if all((pasta / a).exists() for a in arquivos):
            for sufixo, arquivo in zip(("", "-B", "-I", "-BI"), arquivos):
                pdfmetrics.registerFont(TTFont(nome + sufixo, str(pasta / arquivo)))
            registerFontFamily(nome, normal=nome, bold=f"{nome}-B", italic=f"{nome}-I", boldItalic=f"{nome}-BI")
            return nome
    raise RuntimeError("Nenhuma fonte TrueType encontrada para o PDF (Segoe UI ou DejaVu Sans).")
