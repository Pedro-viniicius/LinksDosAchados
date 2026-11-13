#!/usr/bin/env python3
"""Testes do remover_anuncio_inativo, do excluir_item e do mlb_da_rota_inativo do servidor.py (plano
"produto-pausado-descarta" do Achadinho Turbo, etapa E1: parte do Etiqueta do CA4).

Uso:  python3 testes/test_anuncio_inativo.py -v

ACHADINHOS_DB aponta para um diretório temporário antes do import e qualquer saída acidental para a rede bate
num proxy morto. Nenhum teste abre o achadinhos.db real nem o servidor em 8765. Só biblioteca padrão.
"""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix='teste-anuncio-inativo-')
os.environ.update({v: 'http://127.0.0.1:9' for v in ('http_proxy', 'https_proxy', 'ftp_proxy')})
os.environ['no_proxy'] = ''
os.environ['ACHADINHOS_DB'] = os.path.join(TMP, 'achadinhos.db')
sys.path.insert(0, RAIZ)

import genero  # noqa: E402
import servidor as S  # noqa: E402

assert os.path.dirname(S.DB) == TMP, 'o teste não pode tocar o banco real'

MLB = 'MLB1234567890'
OUTRO_MLB = 'MLB9876543210'
ANTIGO = '2026-11-01T08:00:00'
LINK_ML = 'https://meli.la/1AbCdEf'


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


class Base(unittest.TestCase):
    def setUp(self):
        for p in (S.DB, S.DB + '-wal', S.DB + '-shm'):
            if os.path.exists(p):
                os.remove(p)
        S.criar_banco()

    def inserir(self, loja='ml', item_id=MLB, url=LINK_ML, genero_manual=None, **outros):
        """Insere uma linha em items (e, com genero_manual, a correção de público dela). Devolve o id."""
        base = {'loja': loja, 'item_id': item_id, 'cat': 'Perfumes e Perfumaria', 'busca': 'perfume', 'url': url,
                'titulo': 'Perfume Teste 100ml', 'preco': 'R$ 100,00', 'preco_antigo': 'R$ 150,00',
                'desconto': '-33%', 'tem_dados': 1, 'posicao': 1, 'criado_em': ANTIGO, 'atualizado_em': ANTIGO,
                'preco_em': ANTIGO}
        base.update(outros)
        con = sqlite3.connect(S.DB)
        try:
            cur = con.execute(f"INSERT INTO items ({','.join(base)}) VALUES ({','.join('?' * len(base))})",
                              list(base.values()))
            iid = cur.lastrowid
            if genero_manual:
                con.execute('INSERT INTO generos_manuais (item_pk, genero, atualizado_em) VALUES (?,?,?)',
                            (iid, genero_manual, ANTIGO))
            con.commit()
        finally:
            con.close()
        return iid

    def itens(self):
        con = sqlite3.connect(S.DB)
        try:
            return con.execute('SELECT * FROM items ORDER BY id').fetchall()
        finally:
            con.close()

    def correcoes(self):
        con = sqlite3.connect(S.DB)
        try:
            return con.execute('SELECT item_pk, genero FROM generos_manuais ORDER BY item_pk').fetchall()
        finally:
            con.close()

    def remover(self, mlb=MLB, con=None):
        propria = con is None
        con = con or S.conectar()
        try:
            return S.remover_anuncio_inativo(con, mlb)
        finally:
            if propria:
                con.close()


class TestRemover(Base):
    """CA4: apaga só a oferta do ML com aquele código, junto com a correção de público dela."""

    def test_ca4_apaga_a_linha_e_a_correcao_de_publico(self):
        alvo = self.inserir(genero_manual='feminino')
        outro = self.inserir(item_id=OUTRO_MLB, url='https://meli.la/2XyZ', genero_manual='masculino', posicao=2)
        self.assertEqual(self.remover(), 'removido')
        self.assertEqual([r[0] for r in self.itens()], [outro])
        self.assertEqual(self.correcoes(), [(outro, 'masculino')])
        self.assertNotIn(alvo, [r[0] for r in self.itens()])

    def test_ca4_nunca_apaga_amazon_nem_shopee_com_o_mesmo_item_id(self):
        amazon = self.inserir(loja='amazon', url='https://www.amazon.com.br/dp/B0TESTE001?tag=desejodemen01-20',
                              genero_manual='feminino')
        shopee = self.inserir(loja='shopee', url='https://s.shopee.com.br/AbC123', genero_manual='unissex',
                              posicao=2)
        antes_itens, antes_correcoes = self.itens(), self.correcoes()
        with self.assertRaises(S.ErroCliente) as ctx:
            self.remover()
        self.assertEqual((ctx.exception.codigo, ctx.exception.msg), (404, 'oferta do Mercado Livre não encontrada'))
        self.assertEqual(self.itens(), antes_itens)
        self.assertEqual(self.correcoes(), antes_correcoes)
        # com a do ML também no banco, só ela sai
        self.inserir(posicao=3, genero_manual='masculino')
        self.assertEqual(self.remover(), 'removido')
        self.assertEqual(self.itens(), antes_itens)
        self.assertEqual(self.correcoes(), antes_correcoes)
        self.assertEqual(sorted(r[0] for r in self.itens()), sorted((amazon, shopee)))

    def test_ca4_sem_a_oferta_da_404_e_nada_muda(self):
        self.inserir(item_id=OUTRO_MLB, genero_manual='feminino')
        antes_itens, antes_correcoes = self.itens(), self.correcoes()
        with self.assertRaises(S.ErroCliente) as ctx:
            self.remover()
        self.assertEqual((ctx.exception.codigo, ctx.exception.msg), (404, S.ERRO_SEM_OFERTA_ML))
        self.assertEqual((self.itens(), self.correcoes()), (antes_itens, antes_correcoes))

    def test_segunda_remocao_da_404(self):
        self.inserir()
        self.assertEqual(self.remover(), 'removido')
        with self.assertRaises(S.ErroCliente) as ctx:
            self.remover()
        self.assertEqual(ctx.exception.codigo, 404)

    def test_codigo_igual_so_na_caixa_nao_casa(self):
        """item_id é comparado exato: 'mlb…' no banco não é o 'MLB…' pedido."""
        self.inserir(item_id=MLB.lower())
        with self.assertRaises(S.ErroCliente):
            self.remover()
        self.assertEqual(len(self.itens()), 1)

    def test_codigo_fora_do_formato_levanta_antes_de_qualquer_sql(self):
        self.inserir()
        ruins = ('mlb1234567890', 'MLB12345', 'MLB' + '1' * 21, 'MLB1234567890\n', ' MLB1234567890', '', None,
                 'MLB１２３４５６７', "MLB123456' OR 1=1 --", 'MLA1234567890', 'MLB-1234567890', 1234567890)
        for mlb in ruins:
            with self.subTest(mlb=mlb):
                con = mock.MagicMock()
                with self.assertRaises(ValueError):
                    S.remover_anuncio_inativo(con, mlb)
                self.assertEqual(con.execute.call_count, 0)
        self.assertEqual(len(self.itens()), 1)

    def test_limites_do_formato(self):
        for digitos in (6, 20):
            with self.subTest(digitos=digitos):
                mlb = 'MLB' + '7' * digitos
                self.inserir(item_id=mlb)
                self.assertEqual(self.remover(mlb), 'removido')
        self.assertEqual(self.itens(), [])

    def test_procura_e_apaga_dentro_de_begin_immediate(self):
        self.inserir()
        sql = []
        con = S.conectar()
        try:
            con.set_trace_callback(sql.append)
            self.remover(con=con)
            con.set_trace_callback(None)
        finally:
            con.close()
        self.assertEqual(sql[0], 'BEGIN IMMEDIATE')
        self.assertIn("loja='ml' AND item_id=", sql[1])
        self.assertTrue(sql[2].startswith('DELETE FROM items'), sql)
        self.assertTrue(sql[3].startswith('DELETE FROM generos_manuais'), sql)
        self.assertEqual(sql[-1], 'COMMIT')

    def test_transacao_aberta_antes_e_fechada_e_404_nao_deixa_transacao(self):
        con = S.conectar()
        try:
            con.execute("INSERT INTO config VALUES ('teste_anuncio', '1')")   # abre transação implícita
            self.assertTrue(con.in_transaction)
            with self.assertRaises(S.ErroCliente):
                self.remover(con=con)
            self.assertFalse(con.in_transaction)
        finally:
            con.close()
        outra = sqlite3.connect(S.DB)
        try:   # o que estava pendente foi gravado antes do BEGIN IMMEDIATE, como no confirmar_preco_amazon
            self.assertEqual(outra.execute("SELECT valor FROM config WHERE chave='teste_anuncio'").fetchone(), ('1',))
        finally:
            outra.close()

    def test_erro_no_meio_desfaz_tudo(self):
        self.inserir(genero_manual='feminino')
        antes_itens, antes_correcoes = self.itens(), self.correcoes()
        con = S.conectar()
        try:
            with mock.patch.object(genero, 'definir_manual', side_effect=RuntimeError('quebrou')):
                with self.assertRaises(RuntimeError):
                    self.remover(con=con)
            self.assertFalse(con.in_transaction)
        finally:
            con.close()
        self.assertEqual((self.itens(), self.correcoes()), (antes_itens, antes_correcoes))

    def test_outra_conexao_nao_grava_durante_a_remocao(self):
        """BEGIN IMMEDIATE segura a escrita desde a procura: outra conexão sem espera recebe 'locked'."""
        self.inserir()
        bloqueou = []
        original = S.excluir_item

        def no_meio(con, iid):
            outra = sqlite3.connect(S.DB, timeout=0)
            try:
                outra.execute("INSERT INTO config VALUES ('x', '1')")
            except sqlite3.OperationalError:
                bloqueou.append(True)
            finally:
                outra.close()
            original(con, iid)
        with mock.patch.object(S, 'excluir_item', no_meio):
            self.assertEqual(self.remover(), 'removido')
        self.assertEqual(bloqueou, [True])


class TestExcluirItem(Base):
    """excluir_item: o trecho que saiu do do_DELETE. Apaga a linha e a correção, sem commit."""

    def test_apaga_linha_e_correcao_sem_commit(self):
        iid = self.inserir(genero_manual='feminino')
        fica = self.inserir(item_id=OUTRO_MLB, genero_manual='masculino', posicao=2)
        con = S.conectar()
        try:
            S.excluir_item(con, iid)
            self.assertTrue(con.in_transaction)
            self.assertIsNone(con.execute('SELECT 1 FROM items WHERE id=?', (iid,)).fetchone())
            self.assertIsNone(con.execute('SELECT 1 FROM generos_manuais WHERE item_pk=?', (iid,)).fetchone())
            con.rollback()   # sem commit, nada fica gravado
        finally:
            con.close()
        self.assertEqual(len(self.itens()), 2)
        self.assertEqual(self.correcoes(), [(iid, 'feminino'), (fica, 'masculino')])

    def test_id_inexistente_nao_muda_nada(self):
        self.inserir(genero_manual='feminino')
        antes = (self.itens(), self.correcoes())
        con = S.conectar()
        try:
            S.excluir_item(con, 999)
            con.commit()
        finally:
            con.close()
        self.assertEqual((self.itens(), self.correcoes()), antes)


class TestRotaDoCaminho(unittest.TestCase):

    def test_mlb_da_rota_inativo(self):
        p = '/api/v1/'
        casos = {
            f'{p}ml/{MLB}/anuncio-inativo': MLB,
            f'{p}ml/MLB123456/anuncio-inativo': 'MLB123456',
            f'{p}ml/MLB{"9" * 20}/anuncio-inativo': 'MLB' + '9' * 20,
            # a rota, com o código fora do formato: '' (vira 404 "rota não encontrada")
            f'{p}ml/mlb1234567/anuncio-inativo': '',
            f'{p}ml/MLB12345/anuncio-inativo': '',
            f'{p}ml/MLB{"9" * 21}/anuncio-inativo': '',
            f'{p}ml/MLB12345%36/anuncio-inativo': '',
            f'{p}ml//anuncio-inativo': '',
            f'{p}ml/MLB-1234567/anuncio-inativo': '',
            # outro caminho: não é esta rota
            f'{p}ml/{MLB}': None,
            f'{p}ml/{MLB}/anuncio-inativo/': None,
            f'{p}ml/{MLB}/x/anuncio-inativo': None,
            f'{p}ml/{MLB}/anuncio-inativo2': None,
            f'{p}amazon/{MLB}/anuncio-inativo': None,
            f'/api/v2/ml/{MLB}/anuncio-inativo': None,
            f'/x{p}ml/{MLB}/anuncio-inativo': None,
            f'{p}amazon/B0TESTE001/confirmar-preco': None,
        }
        for caminho, esperado in casos.items():
            with self.subTest(caminho=caminho):
                self.assertEqual(S.mlb_da_rota_inativo(caminho), esperado)

    def test_linha_do_log_sem_o_codigo(self):
        casos = {
            f'POST /api/v1/ml/{MLB}/anuncio-inativo HTTP/1.1': 'POST /api/v1/ml/(id)/anuncio-inativo HTTP/1.1',
            f'POST /api/v1/ml/{MLB}/anuncio-inativo?x=segredo HTTP/1.1':
                'POST /api/v1/ml/(id)/anuncio-inativo?(omitida) HTTP/1.1',
            'POST /api/v1/ml/segredo/anuncio-inativo HTTP/1.1': 'POST /api/v1/ml/(id)/anuncio-inativo HTTP/1.1',
            f'GET /api/v1/ml/{MLB}/anuncio-inativo HTTP/1.1': 'GET /api/v1/ml/(id)/anuncio-inativo HTTP/1.1',
            f'POST /api/v1/ml/{MLB} HTTP/1.1': 'POST /api/v1/(outra rota) HTTP/1.1',
            f'POST /api/v1/ml/{MLB}/a/anuncio-inativo HTTP/1.1': 'POST /api/v1/(outra rota) HTTP/1.1',
        }
        for linha, esperado in casos.items():
            with self.subTest(linha=linha):
                self.assertEqual(S.linha_v1_para_log(linha), esperado)


if __name__ == '__main__':
    unittest.main()
