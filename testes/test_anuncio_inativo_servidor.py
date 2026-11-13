#!/usr/bin/env python3
"""Testes da rota POST /api/v1/ml/<MLB>/anuncio-inativo (plano "produto-pausado-descarta" do Achadinho Turbo,
etapa E1: parte do Etiqueta do CA4).

Uso:  python3 testes/test_anuncio_inativo_servidor.py -v

Duas camadas, como no test_confirmar_preco_servidor.py:
- TestRotaEmProcesso: o Handler real neste processo, com S.API_TOKEN e S.HOSTS_LOCAIS trocados (ordem das
  guardas, 500 sem a mensagem da exceção, DELETE /api/items usando o excluir_item).
- TestRotaPeloServidor: o servidor.py de verdade como subprocesso, banco temporário, porta livre e proxy morto
  (guardas, 404, 400, 200 e o log sem o código nem o token).
O token é gerado aqui e nunca é impresso (asserções com mensagem fixa). Nenhum teste cria o api_token.txt do
projeto, toca o achadinhos.db real ou o servidor em 8765. Só biblioteca padrão.
"""
import http.client
import io
import json
import os
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_servidor as TS  # noqa: E402  (ambiente, porta_livre, RAIZ, DB_REAL, PROXIES_MORTOS)

TMP = tempfile.mkdtemp(prefix='achadinhos-inativo-')
# Antes do import: o servidor lê ACHADINHOS_DB ao carregar; a rede bate num proxy morto.
os.environ['ACHADINHOS_DB'] = os.path.join(TMP, 'import.db')
os.environ.update(TS.PROXIES_MORTOS)
os.environ.pop('ACHADINHOS_API_TOKEN_ARQUIVO', None)
sys.path.insert(0, TS.RAIZ)
import servidor as S  # noqa: E402

assert os.path.dirname(S.DB) == TMP, 'o teste não pode tocar o banco real'

VAR_TOKEN = 'ACHADINHOS_API_TOKEN_ARQUIVO'
MLB = 'MLB4455667788'
AUSENTE = 'MLB1000000001'
ROTA = f'/api/v1/ml/{MLB}/anuncio-inativo'
ANTIGO = '2026-11-01T08:00:00'
METODOS_NAO_POST = ('GET', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS')
SEGREDO = 'VALORQUEOCLIENTEMANDOU'


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


def inserir(db, loja='ml', item_id=MLB, url='https://meli.la/1AbC', genero_manual=None, **campos):
    base = {'loja': loja, 'item_id': item_id, 'cat': 'Perfumes e Perfumaria', 'busca': 'perfume', 'url': url,
            'titulo': 'Perfume Teste 100ml', 'preco': 'R$ 100,00', 'preco_antigo': 'R$ 150,00', 'desconto': '-33%',
            'tem_dados': 1, 'posicao': 1, 'criado_em': ANTIGO, 'atualizado_em': ANTIGO, 'preco_em': ANTIGO}
    base.update(campos)
    con = sqlite3.connect(db, timeout=30)
    try:
        iid = con.execute(f"INSERT INTO items ({','.join(base)}) VALUES ({','.join('?' * len(base))})",
                          list(base.values())).lastrowid
        if genero_manual:
            con.execute('INSERT INTO generos_manuais (item_pk, genero, atualizado_em) VALUES (?,?,?)',
                        (iid, genero_manual, ANTIGO))
        con.commit()
    finally:
        con.close()
    return iid


def linhas(db):
    con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    try:
        return (con.execute('SELECT * FROM items ORDER BY id').fetchall(),
                con.execute('SELECT * FROM generos_manuais ORDER BY item_pk').fetchall())
    finally:
        con.close()


def inserir_vizinhos(db):
    """Amazon e Shopee com o mesmo item_id do MLB pedido: a rota nunca as apaga."""
    inserir(db, loja='amazon', url='https://www.amazon.com.br/dp/B0TESTE001?tag=desejodemen01-20',
            genero_manual='feminino', posicao=2)
    inserir(db, loja='shopee', url='https://s.shopee.com.br/AbC123', genero_manual='unissex', posicao=3)


# ------------------------------------------------------------------ Handler neste processo
class TestRotaEmProcesso(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if os.path.realpath(S.DB) == TS.DB_REAL:
            raise RuntimeError('o teste tentou usar o banco real')
        cls.token = secrets.token_urlsafe(32)
        porta = TS.porta_livre()
        for alvo, nome, valor in ((S, 'API_TOKEN', cls.token), (S, 'HOSTS_LOCAIS', (f'localhost:{porta}',))):
            p = mock.patch.object(alvo, nome, valor)
            p.start()
            cls.addClassCleanup(p.stop)
        cls.srv = ThreadingHTTPServer(('127.0.0.1', porta), S.Handler)
        cls.porta = porta
        cls.addClassCleanup(cls.srv.server_close)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.srv.shutdown)

    def setUp(self):
        for p in (S.DB, S.DB + '-wal', S.DB + '-shm'):
            if os.path.exists(p):
                os.remove(p)
        S.criar_banco()
        self.alvo = inserir(S.DB, genero_manual='masculino')
        inserir_vizinhos(S.DB)

    def pedir(self, caminho=ROTA, metodo='POST', headers=None, corpo=None, token=True, host=None):
        """Devolve (status, cabeçalhos, corpo JSON ou None, log do servidor durante o pedido)."""
        h = {'Host': host or f'localhost:{self.porta}'}
        if token:
            h['Authorization'] = f'Bearer {self.token}'
        h.update(headers or {})
        log = io.StringIO()
        with mock.patch('sys.stderr', log):
            con = http.client.HTTPConnection('127.0.0.1', self.porta, timeout=10)
            try:
                con.request(metodo, caminho, body=corpo, headers=h)
                r = con.getresponse()
                dados = r.read()
            finally:
                con.close()
            time.sleep(0.05)
        return r.status, r.headers, (json.loads(dados) if dados else None), log.getvalue()

    def test_ca4_200_apaga_so_a_do_ml(self):
        antes_itens, antes_correcoes = linhas(S.DB)
        st, _, j, _ = self.pedir()
        self.assertEqual((st, j), (200, {'versao': 1, 'resultado': 'removido'}))
        itens, correcoes = linhas(S.DB)
        self.assertEqual(itens, [r for r in antes_itens if r[0] != self.alvo])
        self.assertEqual(correcoes, [r for r in antes_correcoes if r[0] != self.alvo])
        self.assertEqual(len(itens), 2)   # a da Amazon e a da Shopee com o mesmo item_id ficam
        # de novo: a oferta já saiu
        st, _, j, _ = self.pedir()
        self.assertEqual((st, j), (404, {'error': 'oferta do Mercado Livre não encontrada'}))
        self.assertEqual(linhas(S.DB), (itens, correcoes))

    def test_ca4_ordem_das_guardas(self):
        """Host 403 → navegador 403 → 503 → 401 → 405 (Allow: POST) → código 404 → corpo 400 → sem item 404."""
        antes = linhas(S.DB)
        navegador = {'Origin': f'http://localhost:{self.porta}'}
        corpo = {'Content-Type': 'application/json'}
        casos = [
            # (descrição, kwargs do pedir, status, trecho do erro)
            ('host antes de tudo', dict(host='evil.example', token=False, metodo='GET', headers=navegador),
             403, 'host não permitido'),
            ('navegador antes do 401', dict(token=False, headers=navegador), 403, 'navegador'),
            ('sec-fetch-site antes do 401', dict(token=False, headers={'Sec-Fetch-Site': 'same-origin'}),
             403, 'navegador'),
            ('401 antes do 405', dict(token=False, metodo='GET'), 401, 'token'),
            ('401 antes do 404 do código', dict(token=False, caminho='/api/v1/ml/xyz/anuncio-inativo'), 401, 'token'),
            ('405 antes do 404 do código', dict(metodo='GET', caminho='/api/v1/ml/xyz/anuncio-inativo'),
             405, 'só aceita POST'),
            ('404 do código antes do 400 do corpo',
             dict(caminho='/api/v1/ml/xyz/anuncio-inativo', headers=corpo, corpo=b'{}'), 404, 'rota não encontrada'),
            ('400 do corpo antes do 404 da oferta',
             dict(caminho=f'/api/v1/ml/{AUSENTE}/anuncio-inativo', headers=corpo, corpo=b'{}'),
             400, 'não aceita corpo'),
            ('404 da oferta', dict(caminho=f'/api/v1/ml/{AUSENTE}/anuncio-inativo'), 404, 'não encontrada'),
        ]
        for desc, kw, status, trecho in casos:
            with self.subTest(desc):
                st, hd, j, _ = self.pedir(**kw)
                self.assertEqual(st, status, j)
                self.assertIn(trecho, j['error'])
                if status == 405:
                    self.assertEqual(hd.get('Allow'), 'POST')
        with mock.patch.object(S, 'API_TOKEN', None):
            for token in (True, False):
                with self.subTest(api_desligada=token):
                    st, hd, j, _ = self.pedir(token=token)
                    self.assertEqual(st, 503, j)
                    self.assertIsNone(hd.get('WWW-Authenticate'))
            st, _, j, _ = self.pedir(headers=navegador)   # navegador vem antes do 503
            self.assertEqual(st, 403, j)
        self.assertEqual(linhas(S.DB), antes)

    def test_erro_interno_vira_500_so_com_o_tipo(self):
        antes = linhas(S.DB)
        with mock.patch.object(S, 'remover_anuncio_inativo', side_effect=RuntimeError(SEGREDO)):
            st, hd, j, log = self.pedir()
        self.assertEqual((st, j), (500, {'error': 'erro interno na API v1'}))
        self.assertIn('"POST /api/v1/ml/(id)/anuncio-inativo HTTP/1.1" anúncio inativo falhou: RuntimeError', log)
        self.assertNotIn(SEGREDO, log + json.dumps(j) + str(hd))
        self.assertNotIn(MLB, log)
        self.assertEqual(linhas(S.DB), antes)

    def test_erro_do_sqlite_nao_vaza_na_resposta(self):
        """A mensagem do sqlite pode trazer dados: nem na resposta, nem no log."""
        erro = sqlite3.OperationalError(f'no such table: items ({SEGREDO})')
        with mock.patch.object(S, 'excluir_item', side_effect=erro):
            st, hd, j, log = self.pedir()
        self.assertEqual((st, j), (500, {'error': 'erro interno na API v1'}))
        self.assertIn('anúncio inativo falhou: OperationalError', log)
        self.assertNotIn(SEGREDO, log + json.dumps(j) + str(hd))
        self.assertEqual(len(linhas(S.DB)[0]), 3)   # o rollback deixou a do ML no banco

    def test_conexao_das_rotas_get_continua_so_de_leitura(self):
        st, _, j, _ = self.pedir()
        self.assertEqual(st, 200, j)
        visto = {}

        def espia(con, *a, **kw):
            visto['query_only'] = con.execute('PRAGMA query_only').fetchone()[0]
            return {}
        import api_ofertas
        with mock.patch.object(api_ofertas, 'rota', espia):
            self.pedir('/api/v1/ofertas', metodo='GET')
        self.assertEqual(visto, {'query_only': 1})

    def test_rotas_vizinhas_seguem_405_get(self):
        """Outro formato de caminho é outra rota da v1: o POST continua 405 com Allow: GET e nada é apagado."""
        antes = linhas(S.DB)
        for caminho in (f'/api/v1/ml/{MLB}', f'/api/v1/ml/{MLB}/anuncio-inativo/',
                        f'/api/v1/ml/{MLB}/x/anuncio-inativo', f'/api/v1/ml/{MLB}/anuncio-inativo2',
                        f'/api/v1/amazon/{MLB}/anuncio-inativo', '/api/v1/ofertas', '/api/v1/nada'):
            with self.subTest(caminho=caminho):
                st, hd, j, _ = self.pedir(caminho)
                self.assertEqual((st, hd.get('Allow')), (405, 'GET'), j)
        self.assertEqual(linhas(S.DB), antes)

    def test_delete_do_site_usa_o_excluir_item_sem_mudar_o_comportamento(self):
        """O DELETE /api/items/<id> (site, sem token) segue apagando a linha e a correção, agora pelo excluir_item."""
        antes_itens, antes_correcoes = linhas(S.DB)
        with mock.patch.object(S, 'excluir_item', wraps=S.excluir_item) as espiao:
            # sem Origin, como o curl local (ORIGENS_LOCAIS segue a porta padrão, não a deste teste)
            st, _, j, _ = self.pedir(f'/api/items/{self.alvo}', metodo='DELETE', token=False)
        self.assertEqual((st, j), (200, {'ok': True}))
        self.assertEqual(espiao.call_count, 1)
        self.assertEqual(espiao.call_args.args[1], self.alvo)
        itens, correcoes = linhas(S.DB)
        self.assertEqual(itens, [r for r in antes_itens if r[0] != self.alvo])
        self.assertEqual(correcoes, [r for r in antes_correcoes if r[0] != self.alvo])
        # id inexistente: 200 {"ok": true} como antes, nada muda
        st, _, j, _ = self.pedir('/api/items/999', metodo='DELETE', token=False)
        self.assertEqual((st, j), (200, {'ok': True}))
        self.assertEqual(linhas(S.DB), (itens, correcoes))


# ------------------------------------------------------------------ servidor.py de verdade
class TestRotaPeloServidor(unittest.TestCase):
    """servidor.py como subprocesso, com o token num arquivo temporário e a rede num proxy morto."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix='achadinhos-inativo-srv-')
        cls.addClassCleanup(shutil.rmtree, cls.dir, ignore_errors=True)
        cls.db = os.path.join(cls.dir, 'teste.db')
        cls.arquivo_token = os.path.join(cls.dir, 'api_token.txt')
        cls.token = secrets.token_urlsafe(32)
        fd = os.open(cls.arquivo_token, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(cls.token.encode() + b'\n')
        cls.porta = TS.porta_livre()
        cls.log_err = open(os.path.join(cls.dir, 'stderr.log'), 'wb')
        cls.addClassCleanup(cls.log_err.close)
        env = TS.ambiente(cls.db, cls.porta)
        env.update({VAR_TOKEN: cls.arquivo_token, 'ACHADINHOS_DISPARO': '0'})
        cls.proc = subprocess.Popen([sys.executable, '-u', 'servidor.py'], cwd=TS.RAIZ, env=env,
                                    stdout=subprocess.PIPE, stderr=cls.log_err)
        cls.addClassCleanup(cls.parar)
        cls.primeira_linha = cls.proc.stdout.readline().decode()
        for _ in range(100):
            try:
                socket.create_connection(('127.0.0.1', cls.porta), timeout=0.2).close()
                break
            except OSError:
                if cls.proc.poll() is not None:
                    break
                time.sleep(0.05)
        if cls.proc.poll() is not None:
            raise RuntimeError('o servidor de teste saiu: ' + cls.primeira_linha)
        inserir_vizinhos(cls.db)

    @classmethod
    def parar(cls):
        if cls.proc.poll() is None:
            cls.proc.terminate()
            try:
                cls.proc.wait(5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
                cls.proc.wait()
        cls.proc.stdout.close()

    def setUp(self):
        con = sqlite3.connect(self.db, timeout=30)
        try:
            con.execute("DELETE FROM items WHERE loja='ml'")
            con.commit()
        finally:
            con.close()
        inserir(self.db, posicao=4)

    def auth(self, **extra):
        return {'Authorization': f'Bearer {self.token}', **extra}

    def pedir(self, caminho=ROTA, metodo='POST', headers=None, corpo=None, host=None):
        h = {'Host': host or f'localhost:{self.porta}'}
        h.update(headers or {})
        con = http.client.HTTPConnection('127.0.0.1', self.porta, timeout=30)
        try:
            con.request(metodo, caminho, body=corpo, headers=h)
            r = con.getresponse()
            dados = r.read()
        finally:
            con.close()
        self.assertFalse([k for k in r.headers.keys() if k.lower().startswith('access-control-')],
                         f'{metodo} {caminho} respondeu com cabeçalho de CORS')
        return r.status, r.headers, (json.loads(dados) if dados else None)

    def saida(self):
        self.log_err.flush()
        time.sleep(0.1)
        with open(os.path.join(self.dir, 'stderr.log'), encoding='utf-8', errors='replace') as f:
            return f.read()

    def test_ca4_sem_token_401_navegador_403_host_403_outros_metodos_405(self):
        antes = linhas(self.db)
        st, hd, j = self.pedir()
        self.assertEqual((st, hd.get('WWW-Authenticate')), (401, 'Bearer'), j)
        st, _, j = self.pedir(headers={'Authorization': 'Bearer ' + 'x' * 43})
        self.assertEqual(st, 401, j)
        st, _, j = self.pedir(headers={'Authorization': f'Basic {self.token}'})
        self.assertEqual(st, 401, j)
        for extra in ({'Origin': f'http://localhost:{self.porta}'}, {'Origin': 'https://www.mercadolivre.com.br'},
                      {'Sec-Fetch-Site': 'same-origin'}, {'Sec-Fetch-Site': 'cross-site'}):
            with self.subTest(navegador=extra):
                st, hd, j = self.pedir(headers=self.auth(**extra))
                self.assertEqual(st, 403, j)
                self.assertIsNone(hd.get('WWW-Authenticate'))
        st, _, j = self.pedir(headers=self.auth(), host='evil.example')
        self.assertEqual((st, j), (403, {'error': 'host não permitido'}))
        for metodo in METODOS_NAO_POST:
            with self.subTest(metodo=metodo):
                st, hd, _ = self.pedir(metodo=metodo)
                self.assertEqual(st, 401)
                st, hd, _ = self.pedir(metodo=metodo, headers=self.auth())
                self.assertEqual((st, hd.get('Allow')), (405, 'POST'))
        self.assertEqual(linhas(self.db), antes)

    def test_ca4_codigo_fora_do_formato_404(self):
        antes = linhas(self.db)
        for ruim in ('mlb4455667788', 'MLB12345', 'MLB' + '1' * 21, 'MLB445566778%38', '', 'MLA4455667788',
                     'MLB-4455667788', 'MLB4455667788%0A'):
            with self.subTest(ruim=ruim):
                st, _, j = self.pedir(f'/api/v1/ml/{ruim}/anuncio-inativo', headers=self.auth())
                self.assertEqual((st, j), (404, {'error': 'rota não encontrada'}))
        self.assertEqual(linhas(self.db), antes)

    def test_ca4_corpo_400(self):
        antes = linhas(self.db)
        casos = [({'Content-Type': 'application/json'}, b'{}'), ({}, b'x'),
                 ({'Content-Type': 'application/json', 'Transfer-Encoding': 'chunked'}, None)]
        for extra, corpo in casos:
            with self.subTest(extra=extra, corpo=corpo):
                st, _, j = self.pedir(headers=self.auth(**extra), corpo=corpo)
                self.assertEqual((st, j), (400, {'error': 'esta rota não aceita corpo'}))
        self.assertEqual(linhas(self.db), antes)
        # Content-Length: 0 é corpo vazio: passa da guarda e apaga
        st, _, j = self.pedir(headers=self.auth(**{'Content-Length': '0'}))
        self.assertEqual((st, j), (200, {'versao': 1, 'resultado': 'removido'}))

    def test_ca4_sem_a_oferta_404_e_amazon_shopee_intactas(self):
        st, _, j = self.pedir(headers=self.auth())
        self.assertEqual((st, j), (200, {'versao': 1, 'resultado': 'removido'}))
        depois = linhas(self.db)
        self.assertEqual(sorted(r[1] for r in depois[0]), ['amazon', 'shopee'])
        self.assertEqual(len(depois[1]), 2)   # as correções de público delas ficam
        for codigo in (MLB, AUSENTE):
            with self.subTest(codigo=codigo):
                st, _, j = self.pedir(f'/api/v1/ml/{codigo}/anuncio-inativo', headers=self.auth())
                self.assertEqual((st, j), (404, {'error': 'oferta do Mercado Livre não encontrada'}))
        self.assertEqual(linhas(self.db), depois)

    def test_log_sem_token_nem_codigo(self):
        self.pedir(headers=self.auth())
        self.pedir(f'{ROTA}?token={self.token}', headers=self.auth())
        self.pedir(f'/api/v1/ml/{AUSENTE}/anuncio-inativo', headers=self.auth())
        self.pedir(f'/api/v1/ml/MLB{self.token[:10]}/anuncio-inativo', headers=self.auth())
        self.pedir(f'/api/v1/ml/{self.token}/anuncio-inativo', headers=self.auth())
        self.pedir(metodo='GET', headers=self.auth())
        self.pedir()   # 401
        saida = self.saida()
        self.assertFalse(self.token in saida, 'o token apareceu no log do servidor')
        self.assertFalse(self.token[:10] in saida, 'o pedaço do token no lugar do código apareceu no log')
        for codigo in (MLB, AUSENTE, MLB[3:], AUSENTE[3:]):
            self.assertNotIn(codigo, saida)
        self.assertIn('"POST /api/v1/ml/(id)/anuncio-inativo HTTP/1.1" 200', saida)
        self.assertIn('"POST /api/v1/ml/(id)/anuncio-inativo?(omitida) HTTP/1.1"', saida)
        self.assertIn('"POST /api/v1/ml/(id)/anuncio-inativo HTTP/1.1" 404', saida)
        self.assertIn('"GET /api/v1/ml/(id)/anuncio-inativo HTTP/1.1" 405', saida)
        self.assertIn('"POST /api/v1/ml/(id)/anuncio-inativo HTTP/1.1" 401', saida)


if __name__ == '__main__':
    unittest.main()
