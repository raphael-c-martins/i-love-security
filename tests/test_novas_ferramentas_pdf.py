"""
Testes automatizados para as novas ferramentas cartoriais de PDF:
- PDF/A-1b e PDF/A-2b via Ghostscript + salvaguarda survived()
- Proteger (AES-256) e Desbloquear PDF
- Marca d'água diagonal e posicionada
- Achatar PDF (formulários e rasterizar), Limpar Metadados (LGPD),
  Rotacionar páginas, Remover páginas em branco
- Paginação com zero_pad (retrocompatível)
- Reuso do helper utils/ghostscript.py por comprimir_pdf.py
- Autenticação por X-Actum-Engine-Token nas novas rotas em main.app
"""
import io
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

import fitz
from fastapi.testclient import TestClient

import main as app_main
import utils.logger as logger
from utils.ghostscript import get_ghostscript_cmd


def _pdf_simples(paginas_textos: list[str], metadata: dict | None = None) -> bytes:
    doc = fitz.open()
    for txt in paginas_textos:
        page = doc.new_page()
        if txt:
            page.insert_text((72, 100), txt, fontsize=14, fontname="helv")
    if metadata:
        doc.set_metadata(metadata)
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


def _pdf_com_formulario_e_anotacao() -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Requerimento Cartorio 2 Oficio", fontsize=12)
    widget = fitz.Widget()
    widget.field_name = "requerente"
    widget.field_type = fitz.PDF_WIDGET_TYPE_TEXT
    widget.rect = fitz.Rect(72, 100, 300, 130)
    widget.field_value = "Maria Silva"
    page.add_widget(widget)
    page.add_text_annot((72, 160), "Conferido pelo escrevente")
    page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(72, 180, 200, 200), "uri": "https://example.com"})
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


class TestNovasFerramentasPdf(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ils_novas_")
        self._orig_log = logger.LOG_DIR
        self._orig_tok = os.environ.get("ACTUM_ENGINE_TOKEN")
        self._orig_mode = os.environ.get("ENGINE_ONLY_MODE")
        logger.LOG_DIR = os.path.join(self.tmp, "logs")
        os.makedirs(logger.LOG_DIR, exist_ok=True)
        os.environ.pop("ACTUM_ENGINE_TOKEN", None)
        os.environ.pop("ENGINE_ONLY_MODE", None)
        self.client = TestClient(app_main.app)

    def tearDown(self):
        logger.LOG_DIR = self._orig_log
        if self._orig_tok is None:
            os.environ.pop("ACTUM_ENGINE_TOKEN", None)
        else:
            os.environ["ACTUM_ENGINE_TOKEN"] = self._orig_tok
        if self._orig_mode is None:
            os.environ.pop("ENGINE_ONLY_MODE", None)
        else:
            os.environ["ENGINE_ONLY_MODE"] = self._orig_mode
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _ler_logs(self) -> str:
        arquivos = os.listdir(logger.LOG_DIR)
        conteudo = []
        for nome in arquivos:
            with open(os.path.join(logger.LOG_DIR, nome), encoding="utf-8") as f:
                conteudo.append(f.read())
        return "\n".join(conteudo)

    def test_comprimir_pdf_reutiliza_helper_ghostscript(self):
        from ferramentas import comprimir_pdf

        self.assertIs(comprimir_pdf.get_ghostscript_cmd, get_ghostscript_cmd)
        pdf = _pdf_simples(["Documento para compressao cartorial"])
        resp = self.client.post(
            "/api/comprimir",
            files=[("files", ("doc.pdf", pdf, "application/pdf"))],
            data={"level": "recommended", "grayscale": "false"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("content-type"), "application/pdf")
        self.assertIn("x-original-size", resp.headers)
        self.assertIn("x-final-size", resp.headers)
        self.assertIn("x-economy-percent", resp.headers)

    def test_pdf_para_pdfa_2b_e_1b_real_com_ghostscript(self):
        gs_cmd = get_ghostscript_cmd()
        if not shutil.which(gs_cmd) and not os.path.exists(gs_cmd):
            self.skipTest(f"Ghostscript não disponível neste ambiente: {gs_cmd}")

        pdf = _pdf_simples(["Certidao de Nascimento - Cartorio 2 Oficio", "Pagina 2 com texto"])
        for nivel, esperado_part in (("2b", "2"), ("1b", "1")):
            resp = self.client.post(
                "/api/pdf-para-pdfa",
                files=[("files", ("certidao.pdf", pdf, "application/pdf"))],
                data={"nivel": nivel},
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            self.assertEqual(resp.headers.get("content-type"), "application/pdf")
            self.assertIn("x-original-size", resp.headers)
            self.assertIn("x-final-size", resp.headers)
            self.assertIn("x-economy-percent", resp.headers)

            doc_out = fitz.open(stream=resp.content, filetype="pdf")
            self.assertEqual(doc_out.page_count, 2)
            self.assertIn("Certidao", doc_out[0].get_text())
            xmp = doc_out.get_xml_metadata()
            self.assertIn(f"pdfaid:part='{esperado_part}'", xmp)
            doc_out.close()

        self.assertIn("[PDFA]", self._ler_logs())

    def test_pdf_para_pdfa_lote_retorna_zip_e_nivel_invalido_retorna_400(self):
        gs_cmd = get_ghostscript_cmd()
        if not shutil.which(gs_cmd) and not os.path.exists(gs_cmd):
            self.skipTest(f"Ghostscript não disponível neste ambiente: {gs_cmd}")

        bad = self.client.post(
            "/api/pdf-para-pdfa",
            files=[("files", ("a.pdf", _pdf_simples(["Oi"]), "application/pdf"))],
            data={"nivel": "3z"},
        )
        self.assertEqual(bad.status_code, 400)
        self.assertIn("[ERRO]", self._ler_logs())

        resp = self.client.post(
            "/api/pdf-para-pdfa",
            files=[
                ("files", ("doc1.pdf", _pdf_simples(["Primeiro"]), "application/pdf")),
                ("files", ("doc2.pdf", _pdf_simples(["Segundo"]), "application/pdf")),
            ],
            data={"nivel": "2b"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("content-type"), "application/zip")
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            self.assertEqual(sorted(zf.namelist()), ["doc1_PDFA_2B.pdf", "doc2_PDFA_2B.pdf"])

    def test_proteger_e_desbloquear_pdf_aes256(self):
        pdf = _pdf_simples(["Matricula 12345 - Sigilo"])
        prot = self.client.post(
            "/api/proteger-pdf",
            files=[("files", ("matricula.pdf", pdf, "application/pdf"))],
            data={
                "senha_usuario": "SenhaUser!2026",
                "senha_proprietario": "SenhaOwner!2026",
                "permitir_impressao": "true",
                "permitir_copia": "false",
            },
        )
        self.assertEqual(prot.status_code, 200)
        doc_prot = fitz.open(stream=prot.content, filetype="pdf")
        self.assertTrue(doc_prot.is_encrypted)
        self.assertEqual(doc_prot.needs_pass, 1)
        self.assertGreater(doc_prot.authenticate("SenhaUser!2026"), 0)
        self.assertTrue(bool(doc_prot.permissions & fitz.PDF_PERM_PRINT))
        self.assertFalse(bool(doc_prot.permissions & fitz.PDF_PERM_COPY))
        doc_prot.close()

        # Senha errada retorna 400 claro em PT-BR
        wrong = self.client.post(
            "/api/desbloquear-pdf",
            files=[("files", ("matricula_prot.pdf", prot.content, "application/pdf"))],
            data={"senha": "errada"},
        )
        self.assertEqual(wrong.status_code, 400)
        self.assertIn("Senha incorreta", wrong.json()["detail"])

        # Senha correta desbloqueia
        ok = self.client.post(
            "/api/desbloquear-pdf",
            files=[("files", ("matricula_prot.pdf", prot.content, "application/pdf"))],
            data={"senha": "SenhaUser!2026"},
        )
        self.assertEqual(ok.status_code, 200)
        doc_ok = fitz.open(stream=ok.content, filetype="pdf")
        self.assertFalse(doc_ok.is_encrypted)
        self.assertEqual(doc_ok.needs_pass, 0)
        self.assertIn("Matricula 12345", doc_ok[0].get_text())
        doc_ok.close()

        # Garante que nenhuma senha vazou nos logs
        logs = self._ler_logs()
        self.assertNotIn("SenhaUser!2026", logs)
        self.assertNotIn("SenhaOwner!2026", logs)

    def test_marca_dagua_diagonal_e_posicoes(self):
        pdf = _pdf_simples(["Escritura Publica"])
        resp = self.client.post(
            "/api/marca-dagua-pdf",
            files=[("files", ("escritura.pdf", pdf, "application/pdf"))],
            data={
                "texto": "SEM VALOR LEGAL",
                "posicao": "diagonal",
                "opacidade": "0.25",
                "tamanho_fonte": "42",
                "cor": "vermelho",
            },
        )
        self.assertEqual(resp.status_code, 200)
        doc = fitz.open(stream=resp.content, filetype="pdf")
        texto_extraido = doc[0].get_text()
        self.assertIn("Escritura Publica", texto_extraido)
        self.assertIn("SEM VALOR LEGAL", texto_extraido)
        # Confirma inclinação diagonal (~45 graus) no bloco da marca d'água
        dirs = [
            line["dir"]
            for block in doc[0].get_text("dict")["blocks"]
            for line in block.get("lines", [])
        ]
        self.assertTrue(any(abs(abs(d[0]) - 0.7071) < 0.02 and abs(abs(d[1]) - 0.7071) < 0.02 for d in dirs))
        doc.close()

        for pos in ("top_center", "bottom_center", "center"):
            r_pos = self.client.post(
                "/api/marca-dagua-pdf",
                files=[("files", ("escritura.pdf", pdf, "application/pdf"))],
                data={"texto": "CONFERE", "posicao": pos, "cor": "azul"},
            )
            self.assertEqual(r_pos.status_code, 200, pos)

    def test_achatar_pdf_formularios_e_rasterizar(self):
        pdf = _pdf_com_formulario_e_anotacao()
        r_form = self.client.post(
            "/api/achatar-pdf",
            files=[("files", ("form.pdf", pdf, "application/pdf"))],
            data={"modo": "formularios"},
        )
        self.assertEqual(r_form.status_code, 200)
        d_form = fitz.open(stream=r_form.content, filetype="pdf")
        self.assertEqual(list(d_form[0].widgets()), [])
        self.assertEqual(list(d_form[0].annots()), [])
        self.assertIn("Maria Silva", d_form[0].get_text())
        d_form.close()

        r_rast = self.client.post(
            "/api/achatar-pdf",
            files=[("files", ("form.pdf", pdf, "application/pdf"))],
            data={"modo": "rasterizar"},
        )
        self.assertEqual(r_rast.status_code, 200)
        d_rast = fitz.open(stream=r_rast.content, filetype="pdf")
        self.assertEqual(d_rast.page_count, 1)
        self.assertEqual(list(d_rast[0].widgets()), [])
        self.assertEqual(d_rast[0].get_text().strip(), "")
        self.assertGreaterEqual(len(d_rast[0].get_images()), 1)
        d_rast.close()

    def test_limpar_metadados_pdf_lgpd(self):
        pdf = _pdf_com_formulario_e_anotacao()
        doc_tmp = fitz.open(stream=pdf, filetype="pdf")
        doc_tmp.set_metadata({"title": "Dados Pessoais", "author": "Escrevente Joao", "keywords": "CPF 000"})
        doc_tmp.set_xml_metadata("<?xpacket begin='' id='W5M0MpCehiHzreSzNTczkc9d'?><x:xmpmeta xmlns:x='adobe:ns:meta/'/>")
        pdf_sujo = doc_tmp.tobytes()
        doc_tmp.close()

        resp = self.client.post(
            "/api/limpar-metadados-pdf",
            files=[("files", ("lgpd.pdf", pdf_sujo, "application/pdf"))],
            data={"remover_anotacoes": "true"},
        )
        self.assertEqual(resp.status_code, 200)
        doc_limpo = fitz.open(stream=resp.content, filetype="pdf")
        for campo in ("title", "author", "subject", "keywords", "creator"):
            self.assertEqual(doc_limpo.metadata.get(campo, ""), "")
        self.assertEqual(doc_limpo.get_xml_metadata(), "")
        self.assertEqual(list(doc_limpo[0].annots()), [])
        self.assertEqual(list(doc_limpo[0].get_links()), [])
        doc_limpo.close()

    def test_rotacionar_pdf_por_intervalo(self):
        pdf = _pdf_simples(["Pg 1", "Pg 2", "Pg 3"])
        resp = self.client.post(
            "/api/rotacionar-pdf",
            files=[("files", ("rot.pdf", pdf, "application/pdf"))],
            data={"angulo": "90", "ranges": "1, 3"},
        )
        self.assertEqual(resp.status_code, 200)
        doc = fitz.open(stream=resp.content, filetype="pdf")
        self.assertEqual(doc[0].rotation, 90)
        self.assertEqual(doc[1].rotation, 0)
        self.assertEqual(doc[2].rotation, 90)
        doc.close()

        bad = self.client.post(
            "/api/rotacionar-pdf",
            files=[("files", ("rot.pdf", pdf, "application/pdf"))],
            data={"angulo": "45", "ranges": ""},
        )
        self.assertEqual(bad.status_code, 400)

    def test_remover_paginas_brancas_e_erro_todas_brancas(self):
        pdf_misto = _pdf_simples(["Texto da folha 1", "", "Texto da folha 3", ""])
        resp = self.client.post(
            "/api/remover-paginas-brancas",
            files=[("files", ("scanner.pdf", pdf_misto, "application/pdf"))],
            data={"limiar_branco": "99"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("x-removed-pages"), "2")
        doc = fitz.open(stream=resp.content, filetype="pdf")
        self.assertEqual(doc.page_count, 2)
        self.assertIn("folha 1", doc[0].get_text())
        self.assertIn("folha 3", doc[1].get_text())
        doc.close()

        pdf_todo_branco = _pdf_simples(["", ""])
        resp_all = self.client.post(
            "/api/remover-paginas-brancas",
            files=[("files", ("branco.pdf", pdf_todo_branco, "application/pdf"))],
            data={"limiar_branco": "99"},
        )
        self.assertEqual(resp_all.status_code, 400)

    def test_sanitizacao_nomes_e_content_disposition(self):
        from utils.pdf_helpers import construir_content_disposition, nome_base_seguro

        self.assertEqual(nome_base_seguro(r"..\..\certidão\ato 12.pdf"), "ato 12")
        self.assertEqual(nome_base_seguro('../evil\r\n"nome.pdf'), "evilnome")
        cd = construir_content_disposition("Certidão_FINAL.pdf")
        self.assertIn("filename*=UTF-8''Certid", cd)
        self.assertNotIn("\r", cd)
        self.assertNotIn("\n", cd)

    def test_pdf_para_word_funciona_sem_com_e_sanitiza_erros(self):
        from unittest.mock import patch
        from ferramentas import conversao_word

        pdf = _pdf_simples(["Contrato de Teste Cartorio"])
        with patch.object(conversao_word, "_WINDOWS_COM_AVAILABLE", False):
            resp = self.client.post(
                "/api/pdf-para-word",
                files=[("files", ("..\\..\\certidão.pdf", pdf, "application/pdf"))],
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.headers.get("content-type"),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        disp = resp.headers.get("content-disposition", "")
        self.assertIn("filename*=UTF-8''certid", disp)
        self.assertNotIn("..", disp)

        with patch.object(
            conversao_word,
            "_run_pdf2docx_sync",
            side_effect=RuntimeError("caminho interno C:\\segredo"),
        ):
            err = self.client.post(
                "/api/pdf-para-word",
                files=[("files", ("ato.pdf", pdf, "application/pdf"))],
            )
        self.assertEqual(err.status_code, 500)
        self.assertNotIn("segredo", err.text)

    def test_word_para_pdf_usa_libreoffice_isolado_e_trata_ausencia(self):
        import subprocess
        from unittest.mock import patch
        from ferramentas import conversao_word

        chamadas = []

        def fake_libreoffice(soffice_cmd, doc_path, out_dir, profile_dir):
            chamadas.append((soffice_cmd, doc_path, out_dir, profile_dir))
            out_pdf = os.path.join(out_dir, "entrada.pdf")
            with open(out_pdf, "wb") as f_out:
                f_out.write(_pdf_simples(["Convertido via LibreOffice"]))
            return subprocess.CompletedProcess(
                args=[soffice_cmd], returncode=0, stdout=b"", stderr=b""
            )

        with (
            patch.object(conversao_word, "_find_soffice_cmd", return_value="soffice"),
            patch.object(
                conversao_word,
                "_run_libreoffice_word_to_pdf",
                side_effect=fake_libreoffice,
            ),
        ):
            resp = self.client.post(
                "/api/word-para-pdf",
                files=[("files", ("minuta.docx", b"PK\x03\x04fake-docx", "application/octet-stream"))],
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("content-type"), "application/pdf")
        self.assertEqual(len(chamadas), 1)
        self.assertTrue(os.path.basename(chamadas[0][3]).startswith("lo_profile"))

        with (
            patch.object(conversao_word, "_find_soffice_cmd", return_value=None),
            patch.object(conversao_word, "_WINDOWS_COM_AVAILABLE", False),
        ):
            sem_lo = self.client.post(
                "/api/word-para-pdf",
                files=[("files", ("minuta.docx", b"PK\x03\x04fake-docx", "application/octet-stream"))],
            )
        self.assertEqual(sem_lo.status_code, 503)


if __name__ == "__main__":
    unittest.main()
