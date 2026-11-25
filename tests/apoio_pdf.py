"""PDF mínimo e válido gerado em memória para os testes (texto simples, uma linha por página; sem bibliotecas novas)."""


def pdf_com_paginas(textos):
    """Bytes de um PDF com uma página por texto (página vazia quando o texto é ""). Só ASCII no texto."""
    objetos = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for t in textos:
        conteudo = f"BT /F1 12 Tf 72 720 Td ({t}) Tj ET".encode("latin-1") if t else b""
        objetos.append(f"<< /Length {len(conteudo)} >>\nstream\n".encode("latin-1") + conteudo + b"\nendstream")
        n_conteudo = len(objetos)
        objetos.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> "
                       f"/Contents {n_conteudo} 0 R >>")
        kids.append(f"{len(objetos)} 0 R")
    objetos[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    saida = bytearray(b"%PDF-1.4\n")
    deslocamentos = []
    for i, o in enumerate(objetos, start=1):
        deslocamentos.append(len(saida))
        corpo = o if isinstance(o, bytes) else o.encode("latin-1")
        saida += f"{i} 0 obj\n".encode() + corpo + b"\nendobj\n"
    xref = len(saida)
    saida += f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n".encode()
    for d in deslocamentos:
        saida += f"{d:010d} 00000 n \n".encode()
    saida += f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(saida)
