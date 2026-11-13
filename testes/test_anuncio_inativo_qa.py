#!/usr/bin/env python3
"""Testes de QA da rota POST /api/v1/ml/<MLB>/anuncio-inativo (plano "produto-pausado-descarta" do Achadinho
Turbo, etapas E1 e E2: parte do Etiqueta do CA4 e CA6).

Uso:  python3 testes/test_anuncio_inativo_qa.py -v   (com os proxies em 127.0.0.1:9, como no verificar.py)

Complementa test_anuncio_inativo.py e test_anuncio_inativo_servidor.py (do dev) sem repetir o que eles provam.
Tudo aqui passa pelo servidor.py de verdade, como subprocesso, com banco temporário, porta livre, token num
arquivo temporário e a rede num proxy morto. Os pedidos de borda usam socket cru, porque o http.client
corrige o que mandamos (Content-Length, caminho, métodos).

Cobre: bordas do código MLB (maiúsculas, tamanhos 5/6/20/21, zeros à esquerda, %2F, barra a mais, ?consulta,
espaço, dígitos que não são ASCII); Content-Length ausente, 0 e diferente de 0, chunked; métodos; rotas
vizinhas; a ordem das guardas com a API desligada; atomicidade (a falha na 2ª instrução desfaz a 1ª) e que a
mensagem de uma falha não vaza; espera pela trava de escrita de outra conexão; concorrência (um só 200);
efeito em /ofertas e /categorias; DELETE do site e confirmar-preco sem regressão; reinserção pela coleta;
log; e o contrato escrito em api-ofertas.md, CLAUDE.md e README.md contra o servidor.

Nada aqui toca o achadinhos.db real, o api_token.txt do projeto, o servidor em 8765 ou a rede. Só biblioteca
padrão.
"""
import http.client
import json
import os
import re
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
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_servidor as TS  # noqa: E402  (ambiente, porta_livre, RAIZ)

MLB = 'MLB4455667788'
ROTA = f'/api/v1/ml/{MLB}/anuncio-inativo'
ANTIGO = '2026-11-01T08:00:00'
SEGREDO = 'SEGREDODOTRIGGER'
FOTO = {'amazon': 'https://m.media-amazon.com/images/I/71teste.jpg',
        'ml': 'https://http2.mlstatic.com/D_teste.jpg'}
RAIZ_PROJETO = TS.RAIZ
OK = '{"versao": 1, "resultado": "removido"}'
SEM_OFERTA = {'error': 'oferta do Mercado Livre não encontrada'}
SEM_ROTA = {'error': 'rota não encontrada'}
SO_POST = {'error': 'método não permitido: esta rota só aceita POST'}
SEM_CORPO = {'error': 'esta rota não aceita corpo'}


def agora_texto():
    return datetime.now().isoformat(timespec='seconds')


def inserir(db, loja='ml', item_id=MLB, url=None, genero_manual=None, preco_em=ANTIGO, **campos):
    url = url or {'ml': 'https://meli.la/1AbC', 'amazon': 'https://www.amazon.com.br/dp/B0TESTE001?tag=desejodemen01-20',
                  'shopee': 'https://s.shopee.com.br/AbC123'}[loja]
    base = {'loja': loja, 'item_id': item_id, 'cat': 'Perfumes e Perfumaria', 'busca': 'perfume', 'url': url,
            'titulo': 'Perfume Teste 100ml', 'preco': 'R$ 100,00', 'preco_antigo': 'R$ 150,00', 'desconto': '-33%',
            'imagem': FOTO.get(loja, ''), 'tem_dados': 1, 'posicao': 1, 'criado_em': ANTIGO,
            'atualizado_em': ANTIGO, 'preco_em': preco_em}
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


def estado(db):
    """(items, generos_manuais) inteiros, lidos em modo somente leitura."""
    con = sqlite3.connect(f'file:{db}?mode=ro', uri=True, timeout=30)
    try:
        return (con.execute('SELECT * FROM items ORDER BY id').fetchall(),
                con.execute('SELECT * FROM generos_manuais ORDER BY item_pk').fetchall())
    finally:
        con.close()


def ids_ml(db):
    con = sqlite3.connect(f'file:{db}?mode=ro', uri=True, timeout=30)
    try:
        return sorted(r[0] for r in con.execute("SELECT item_id FROM items WHERE loja='ml'"))
    finally:
        con.close()


def requisicao(metodo, caminho, extras=(), corpo=b'', host=None, porta=None, versao='HTTP/1.1'):
    """Bytes de um pedido HTTP escritos à mão: nenhum cabeçalho além dos pedidos (nem Content-Length)."""
    linhas = [f'{metodo} {caminho} {versao}', f'Host: {host or f"localhost:{porta}"}', *extras]
    return ('\r\n'.join(linhas) + '\r\n\r\n').encode('latin-1') + corpo


def bruto(porta, dados, timeout=15):
    """Manda os bytes, lê até o servidor fechar (HTTP/1.0). Devolve (status, cabeçalhos em minúsculas, corpo)."""
    s = socket.create_connection(('127.0.0.1', porta), timeout=timeout)
    try:
        s.sendall(dados)
        lido = b''
        while True:
            try:
                pedaco = s.recv(65536)
            except ConnectionResetError:
                break
            if not pedaco:
                break
            lido += pedaco
    finally:
        s.close()
    cab, _, corpo = lido.partition(b'\r\n\r\n')
    linhas = cab.decode('latin-1').split('\r\n')
    partes = linhas[0].split()
    status = int(partes[1]) if lido and len(partes) > 1 and partes[0].startswith('HTTP/') and partes[1].isdigit() else 0
    headers = {}
    for ln in linhas[1:]:
        k, sep, v = ln.partition(': ')
        if sep:
            headers[k.lower()] = v
    return status, headers, corpo


def json_ou_none(corpo):
    return json.loads(corpo) if corpo else None


class Servidor:
    """servidor.py como subprocesso, banco e porta próprios. `token` None = API desligada (sem arquivo)."""

    def __init__(self, com_token=True):
        self.dir = tempfile.mkdtemp(prefix='achadinhos-inativo-qa-')
        self.db = os.path.join(self.dir, 'teste.db')
        self.porta = TS.porta_livre()
        self.token = secrets.token_urlsafe(32) if com_token else None
        env = TS.ambiente(self.db, self.porta)
        env['ACHADINHOS_DISPARO'] = '0'
        if com_token:
            arq = os.path.join(self.dir, 'api_token.txt')
            fd = os.open(arq, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'wb') as f:
                f.write(self.token.encode() + b'\n')
            env['ACHADINHOS_API_TOKEN_ARQUIVO'] = arq
        self.log_err = open(os.path.join(self.dir, 'stderr.log'), 'wb')
        self.proc = subprocess.Popen([sys.executable, '-u', 'servidor.py'], cwd=RAIZ_PROJETO, env=env,
                                     stdout=subprocess.PIPE, stderr=self.log_err)
        primeira = self.proc.stdout.readline().decode()
        for _ in range(100):
            try:
                socket.create_connection(('127.0.0.1', self.porta), timeout=0.2).close()
                break
            except OSError:
                if self.proc.poll() is not None:
                    break
                time.sleep(0.05)
        if self.proc.poll() is not None:
            self.parar()
            raise RuntimeError('o servidor de teste saiu: ' + primeira)

    def parar(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc.stdout.close()
        self.log_err.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def saida(self):
        self.log_err.flush()
        time.sleep(0.15)
        with open(os.path.join(self.dir, 'stderr.log'), encoding='utf-8', errors='replace') as f:
            return f.read()

    # -- pedidos
    def auth(self, token=None):
        return f'Authorization: Bearer {token or self.token}'

    def pedir(self, caminho=ROTA, metodo='POST', extras=(), corpo=b'', com_token=True, host=None):
        ex = list(extras)
        if com_token and self.token and not any(e.lower().startswith('authorization:') for e in ex):
            ex.append(self.auth())
        st, hd, cp = bruto(self.porta, requisicao(metodo, caminho, ex, corpo, host=host, porta=self.porta))
        return st, hd, json_ou_none(cp) if cp.startswith(b'{') else cp

    def pedido_http(self, metodo, caminho, headers=None, corpo=None):
        con = http.client.HTTPConnection('127.0.0.1', self.porta, timeout=30)
        try:
            h = {'Host': f'localhost:{self.porta}'}
            h.update(headers or {})
            con.request(metodo, caminho, body=corpo, headers=h)
            r = con.getresponse()
            dados = r.read()
        finally:
            con.close()
        return r.status, r.headers, (json.loads(dados) if dados else None)


class Base(unittest.TestCase):
    """Um servidor por classe; antes de cada teste, o banco só tem as duas vizinhas (Amazon e Shopee) com o
    mesmo item_id do MLB, cada uma com a sua correção de público."""
    COM_TOKEN = True

    @classmethod
    def setUpClass(cls):
        cls.srv = Servidor(cls.COM_TOKEN)
        cls.addClassCleanup(cls.srv.parar)
        cls.db = cls.srv.db

    def setUp(self):
        con = sqlite3.connect(self.db, timeout=30)
        try:
            for sql in ('DROP TRIGGER IF EXISTS qa_falha', 'DELETE FROM generos_manuais', 'DELETE FROM items'):
                con.execute(sql)
            con.commit()
        finally:
            con.close()
        self.amazon = inserir(self.db, loja='amazon', genero_manual='feminino', posicao=2)
        self.shopee = inserir(self.db, loja='shopee', genero_manual='unissex', posicao=3)

    def sem_mudanca(self, antes):
        self.assertEqual(estado(self.db), antes, 'o banco mudou')


# ------------------------------------------------------------------ bordas do código
class TestCodigo(Base):

    def test_ca4_tamanhos_e_zeros_a_esquerda_apagam_so_o_codigo_exato(self):
        """6 e 20 dígitos são válidos; zeros à esquerda não são normalizados (MLB0123456 não é MLB123456)."""
        codigos = ['MLB000001', 'MLB123456', 'MLB0123456', 'MLB' + '9' * 20, 'MLB' + '0' * 6 + '1']
        # 'MLB000001' é igual ao último: o conjunto tem 4 linhas diferentes
        codigos = sorted(set(codigos))
        for c in codigos:
            inserir(self.db, item_id=c, posicao=10)
        restantes = list(codigos)
        for c in codigos:
            with self.subTest(codigo=c):
                st, _, j = self.srv.pedir(f'/api/v1/ml/{c}/anuncio-inativo')
                self.assertEqual((st, j), (200, {'versao': 1, 'resultado': 'removido'}))
                restantes.remove(c)
                self.assertEqual(ids_ml(self.db), sorted(restantes))

    def test_ca4_codigo_que_e_prefixo_ou_extensao_de_outro_nao_apaga_o_vizinho(self):
        """Casa o item_id inteiro: MLB445566778 e MLB44556677881 (prefixo e extensão do código) ficam."""
        vizinhos = ['MLB445566778', 'MLB44556677881', 'MLB4455667788', 'MLB1455667788']
        for c in vizinhos:
            inserir(self.db, item_id=c, posicao=10)
        st, _, j = self.srv.pedir()
        self.assertEqual((st, j), (200, {'versao': 1, 'resultado': 'removido'}))
        self.assertEqual(ids_ml(self.db), sorted(set(vizinhos) - {MLB}))
        # sem o código exato no banco, o que sobrou (prefixo e extensão dele) não casa: 404 e nada muda
        antes = estado(self.db)
        st, _, j = self.srv.pedir()
        self.assertEqual((st, j), (404, SEM_OFERTA))
        self.sem_mudanca(antes)

    def test_ca4_fora_do_formato_404_e_a_linha_com_esse_item_id_fica(self):
        """Linhas do ML cujo item_id está fora do formato existem no banco: a rota nunca as alcança."""
        fora = ['MLB12345', 'MLB' + '1' * 21, 'mlb4455667788', 'MLA4455667788', 'MLB-4455667788',
                'MLB4455667788 ', ' MLB4455667788']
        for c in fora:
            inserir(self.db, item_id=c, posicao=10)
        antes = estado(self.db)
        casos = {
            'cinco dígitos': 'MLB12345', 'vinte e um dígitos': 'MLB' + '1' * 21,
            'minúsculas': 'mlb4455667788', 'outro país': 'MLA4455667788', 'hífen': 'MLB-4455667788',
            'espaço no fim (%20)': 'MLB4455667788%20', 'espaço no começo (%20)': '%20MLB4455667788',
            'dígito árabe-índico': 'MLB%D9%A4%D9%A4%D9%A5%D9%A5%D9%A6%D9%A6',
            'dígito de largura total': 'MLB%EF%BC%94%EF%BC%94%EF%BC%95%EF%BC%95%EF%BC%96%EF%BC%96',
            'barra codificada no código': 'MLB4455667788%2Fx',
            'só MLB': 'MLB', 'vazio': '', 'ponto e vírgula': 'MLB4455667788;x=1',
            'nulo codificado': 'MLB4455667788%00', 'quebra de linha codificada': 'MLB4455667788%0A',
            'dois códigos': 'MLB4455667788,MLB4455667789', 'ponto': 'MLB4455667788.',
        }
        for desc, c in casos.items():
            caminho = f'/api/v1/ml/{c}/anuncio-inativo'
            with self.subTest(desc):
                st, _, j = self.srv.pedir(caminho)
                self.assertEqual((st, j), (404, SEM_ROTA))
        # barra a mais, no meio e nas pontas: é outra rota da v1 (o POST segue 405 com Allow: GET)
        for caminho in (f'/api/v1/ml/{MLB}//anuncio-inativo', f'//api/v1/ml//{MLB}/anuncio-inativo',
                        f'/api/v1/ml/{MLB}/anuncio-inativo/', f'/api/v1/ml/{MLB}/anuncio-inativo//',
                        f'/api/v1/ml/{MLB}/anuncio-inativo.json', f'/api/v1/ml/{MLB}%2Fanuncio-inativo', f'/api/v1/ml/{MLB}/Anuncio-Inativo',
                        f'/api/v1/ml/{MLB}/anuncio_inativo', f'/api/v1/ML/{MLB}/anuncio-inativo',
                        f'/api/v1/ml/../ml/{MLB}/anuncio-inativo', f'/api/v1/ml/./{MLB}/anuncio-inativo'):
            with self.subTest(caminho=caminho):
                st, hd, j = self.srv.pedir(caminho)
                self.assertIn(st, (404, 405), j)
        self.sem_mudanca(antes)

    def test_ca4_codigo_com_espaco_no_caminho_cru_e_recusado_pelo_http(self):
        inserir(self.db, item_id='MLB 4455667788', posicao=10)
        antes = estado(self.db)
        st, _, _ = bruto(self.srv.porta, requisicao('POST', '/api/v1/ml/MLB 4455667788/anuncio-inativo',
                                                    [self.srv.auth(), 'Content-Length: 0'], porta=self.srv.porta))
        self.assertEqual(st, 400)
        self.sem_mudanca(antes)

    def test_ca4_consulta_e_ignorada_e_fragmento_nao_vira_rota(self):
        """?consulta não muda nada (a rota não tem parâmetro); `#x` colado ao caminho deixa de ser a rota."""
        antes = estado(self.db)
        st, hd, j = self.srv.pedir(f'/api/v1/ml/{MLB}/anuncio-inativo#x')
        self.assertEqual((st, hd.get('allow')), (405, 'GET'), j)
        st, hd, j = self.srv.pedir(f'/api/v1/ml/{MLB}#/anuncio-inativo')   # o código vira "MLB…#": fora do formato
        self.assertEqual((st, j), (404, SEM_ROTA))
        self.sem_mudanca(antes)
        inserir(self.db, item_id='MLB1000000002', posicao=10)
        st, _, j = self.srv.pedir('/api/v1/ml/MLB1000000002/anuncio-inativo?consulta=1&loja=amazon')
        self.assertEqual((st, j), (200, {'versao': 1, 'resultado': 'removido'}))
        self.assertEqual(ids_ml(self.db), [])

    def test_ca4_so_o_ml_e_apagado_mesmo_com_o_mesmo_item_id_nas_outras_lojas(self):
        """O esquema impede duas linhas do ML com o mesmo item_id (UNIQUE loja+item_id); Amazon e Shopee com o
        mesmo código convivem e não são tocadas."""
        inserir(self.db, loja='ml', genero_manual='masculino', posicao=1)
        inserir(self.db, loja='amazon', item_id='MLB0000009', posicao=10)
        with self.assertRaises(sqlite3.IntegrityError):
            inserir(self.db, loja='ml', posicao=9)   # segunda do ML com o mesmo item_id
        # as vizinhas (Amazon e Shopee) com o mesmo item_id do MLB já estão no setUp
        antes_itens, antes_correcoes = estado(self.db)
        st, _, j = self.srv.pedir()
        self.assertEqual((st, j), (200, {'versao': 1, 'resultado': 'removido'}))
        itens, correcoes = estado(self.db)
        self.assertEqual(sorted(r[1] for r in itens), ['amazon', 'amazon', 'shopee'])
        self.assertEqual([r[0] for r in itens], [r[0] for r in antes_itens if r[1] != 'ml'])
        self.assertEqual(sorted(r[0] for r in correcoes), sorted([self.amazon, self.shopee]))
        # a Amazon e a Shopee com o código que a rota recebeu continuam lá
        self.assertEqual(sorted((r[1], r[2]) for r in itens if r[2] == MLB), [('amazon', MLB), ('shopee', MLB)])


# ------------------------------------------------------------------ corpo, métodos e guardas
class TestCorpoMetodosGuardas(Base):

    def pedir_cru(self, extras=(), corpo=b'', metodo='POST', caminho=ROTA, com_token=True):
        ex = ([self.srv.auth()] if com_token else []) + list(extras)
        st, hd, cp = bruto(self.srv.porta, requisicao(metodo, caminho, ex, corpo, porta=self.srv.porta))
        return st, hd, (json.loads(cp) if cp.startswith(b'{') else cp)

    def test_ca4_content_length_ausente_ou_zero_apaga(self):
        for extras in ([], ['Content-Length: 0'], ['Content-Length:   0  '], ['content-length: 0']):
            with self.subTest(extras=extras):
                inserir(self.db, posicao=10)
                st, _, j = self.pedir_cru(extras)
                self.assertEqual((st, j), (200, {'versao': 1, 'resultado': 'removido'}))
                self.assertEqual(ids_ml(self.db), [])

    def test_ca4_qualquer_corpo_da_400_e_nao_apaga(self):
        inserir(self.db, posicao=10)
        antes = estado(self.db)
        casos = [
            (['Content-Length: 2', 'Content-Type: application/json'], b'{}'),
            (['Content-Length: 1'], b' '),
            (['Content-Length: 5'], b'abcde'),
            (['Content-Length: 1', 'Content-Length: 0'], b'x'),   # dois cabeçalhos, um deles != 0
            (['Content-Length: 0', 'Content-Length: 1'], b'x'),
            (['Transfer-Encoding: chunked'], b'0\r\n\r\n'),
            (['Transfer-Encoding: chunked', 'Content-Length: 0'], b'0\r\n\r\n'),
            (['Transfer-Encoding: identity'], b''),
            (['Content-Length: abc'], b''),
            (['Content-Length: -1'], b''),
            (['Content-Length: +0'], b''),
        ]
        for extras, corpo in casos:
            with self.subTest(extras=extras, corpo=corpo):
                st, _, j = self.pedir_cru(extras, corpo)
                self.assertIn(st, (400,), j)
                if st == 400 and isinstance(j, dict):
                    self.assertEqual(j, SEM_CORPO)
        self.sem_mudanca(antes)

    def test_ca4_corpo_grande_nao_apaga_e_nao_trava(self):
        """1 MB de corpo: o servidor não o lê (HTTP/1.0 fecha) e não apaga; a resposta pode se perder no reset."""
        inserir(self.db, posicao=10)
        antes = estado(self.db)
        t0 = time.monotonic()
        st, _, j = self.pedir_cru(['Content-Length: 1048576'], b'x' * 1048576)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertIn(st, (0, 400))   # 0 = reset da conexão antes de ler a resposta
        self.sem_mudanca(antes)
        st, _, j = self.pedir_cru()   # e o servidor continua de pé
        self.assertEqual((st, j), (200, {'versao': 1, 'resultado': 'removido'}))

    def test_ca4_metodos_diferentes_de_post_dao_405_allow_post_e_nao_apagam(self):
        inserir(self.db, posicao=10)
        antes = estado(self.db)
        for metodo in ('GET', 'HEAD', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'):
            with self.subTest(metodo=metodo):
                st, hd, cp = bruto(self.srv.porta, requisicao(metodo, ROTA, [self.srv.auth(), 'Content-Length: 0'],
                                                              porta=self.srv.porta))
                self.assertEqual((st, hd.get('allow')), (405, 'POST'))
                self.assertNotIn('access-control-allow-origin', hd)
                self.assertEqual(cp == b'', metodo == 'HEAD', 'só o HEAD vem sem corpo')
                if metodo != 'HEAD':
                    self.assertEqual(json.loads(cp), SO_POST)
        self.sem_mudanca(antes)

    def test_metodo_desconhecido_ou_em_minusculas_nao_chega_na_rota(self):
        inserir(self.db, posicao=10)
        antes = estado(self.db)
        for metodo in ('TRACE', 'CONNECT', 'post', 'Post', 'PROPFIND', 'PURGE'):
            with self.subTest(metodo=metodo):
                st, _, _ = bruto(self.srv.porta, requisicao(metodo, ROTA, [self.srv.auth()], porta=self.srv.porta))
                self.assertIn(st, (400, 501), metodo)
        self.sem_mudanca(antes)

    def test_http_1_0_sem_host_e_host_sem_porta(self):
        """Pedido HTTP/1.0 sem Host e Host sem a porta do servidor: 403 antes de qualquer outra coisa."""
        inserir(self.db, posicao=10)
        antes = estado(self.db)
        sem_host = f'POST {ROTA} HTTP/1.0\r\n{self.srv.auth()}\r\n\r\n'.encode()
        st, _, cp = bruto(self.srv.porta, sem_host)
        self.assertEqual((st, json.loads(cp)), (403, {'error': 'host não permitido'}))
        for host in ('localhost', '127.0.0.1', 'localhost:1', 'evil.example', f'localhost:{self.srv.porta}.evil.example'):
            with self.subTest(host=host):
                st, _, cp = bruto(self.srv.porta, requisicao('POST', ROTA, [self.srv.auth()], host=host))
                self.assertEqual((st, json.loads(cp)), (403, {'error': 'host não permitido'}))
        self.sem_mudanca(antes)

    def test_ca4_autenticacao_so_pelo_cabecalho_bearer_e_exata(self):
        inserir(self.db, posicao=10)
        antes = estado(self.db)
        erro_token = 'token ausente ou inválido: envie Authorization: Bearer <token>'
        t = self.srv.token
        casos = {
            'sem cabeçalho': ([], ROTA), 'token na query': ([], f'{ROTA}?token={t}'),
            'token na query com cabeçalho errado': (['Authorization: Bearer ' + 'a' * len(t)], f'{ROTA}?token={t}'),
            'esquema Basic': ([f'Authorization: Basic {t}'], ROTA), 'sem esquema': ([f'Authorization: {t}'], ROTA),
            'Bearer sem token': (['Authorization: Bearer'], ROTA), 'um caractere a menos': ([f'Authorization: Bearer {t[:-1]}'], ROTA),
            'um caractere a mais': ([f'Authorization: Bearer {t}x'], ROTA),
            'maiúsculas trocadas': ([f'Authorization: Bearer {t.swapcase()}'], ROTA),
            'dois cabeçalhos iguais': ([f'Authorization: Bearer {t}', f'Authorization: Bearer {t}'], ROTA),
            'token não ASCII': (['Authorization: Bearer ' + 'é' * 10], ROTA),
            'cookie não autentica': ([f'Cookie: token={t}', f'X-Api-Token: {t}'], ROTA),
            'código inválido, sem token': ([], '/api/v1/ml/xyz/anuncio-inativo'),
        }
        for desc, (extras, caminho) in casos.items():
            with self.subTest(desc):
                st, hd, cp = bruto(self.srv.porta, requisicao('POST', caminho, extras, porta=self.srv.porta))
                self.assertEqual((st, hd.get('www-authenticate')), (401, 'Bearer'))
                self.assertEqual(json.loads(cp), {'error': erro_token})
        self.sem_mudanca(antes)
        # o esquema vale sem diferenciar maiúsculas e espaço em volta não atrapalha
        for i, extra in enumerate((f'Authorization: bearer {t}', f'Authorization: BEARER {t}', f'Authorization: Bearer {t}  ')):
            with self.subTest(esquema=extra.split()[1]):
                codigo = f'MLB30000{i}'
                inserir(self.db, item_id=codigo, posicao=20 + i)
                st, _, cp = bruto(self.srv.porta, requisicao('POST', f'/api/v1/ml/{codigo}/anuncio-inativo', [extra],
                                                             porta=self.srv.porta))
                self.assertEqual(st, 200, cp)
                self.assertNotIn(codigo, ids_ml(self.db))

    def test_ca4_ordem_completa_das_guardas_com_tudo_errado_ao_mesmo_tempo(self):
        """Cada guarda mais cedo vence as seguintes mesmo quando todas as outras também falham."""
        antes = estado(self.db)
        ruim = '/api/v1/ml/xyz/anuncio-inativo'
        nav = 'Origin: http://localhost'
        com_corpo = ['Content-Length: 1']
        # 1. Host errado ganha de tudo
        st, _, cp = bruto(self.srv.porta, requisicao('GET', ruim, [nav, 'Sec-Fetch-Site: cross-site'] + com_corpo,
                                                     host='evil.example', corpo=b'x'))
        self.assertEqual((st, json.loads(cp)['error']), (403, 'host não permitido'))
        # 2. navegador ganha de 401, 405, 404 e 400
        st, _, cp = bruto(self.srv.porta, requisicao('GET', ruim, [nav, 'Authorization: Bearer errado'] + com_corpo,
                                                     porta=self.srv.porta, corpo=b'x'))
        self.assertEqual((st, json.loads(cp)['error']), (403, 'a API v1 não aceita pedidos de navegador'))
        st, _, cp = bruto(self.srv.porta, requisicao('POST', ROTA, ['Sec-Fetch-Site: none', self.srv.auth()],
                                                     porta=self.srv.porta))
        self.assertEqual(st, 403)   # qualquer valor de Sec-Fetch-Site, até "none"
        # 3. 401 ganha de 405, 404 e 400
        st, _, cp = bruto(self.srv.porta, requisicao('GET', ruim, ['Authorization: Bearer errado'] + com_corpo,
                                                     porta=self.srv.porta, corpo=b'x'))
        self.assertEqual(st, 401)
        # 4. 405 ganha de 404 e 400
        st, hd, cp = bruto(self.srv.porta, requisicao('PUT', ruim, [self.srv.auth()] + com_corpo,
                                                      porta=self.srv.porta, corpo=b'x'))
        self.assertEqual((st, hd.get('allow')), (405, 'POST'))
        # 5. 404 do código ganha de 400 do corpo
        st, _, cp = bruto(self.srv.porta, requisicao('POST', ruim, [self.srv.auth()] + com_corpo,
                                                     porta=self.srv.porta, corpo=b'x'))
        self.assertEqual((st, json.loads(cp)), (404, SEM_ROTA))
        # 6. 400 do corpo ganha de 404 da oferta
        st, _, cp = bruto(self.srv.porta, requisicao('POST', '/api/v1/ml/MLB1000000001/anuncio-inativo',
                                                     [self.srv.auth()] + com_corpo, porta=self.srv.porta, corpo=b'x'))
        self.assertEqual((st, json.loads(cp)), (400, SEM_CORPO))
        self.sem_mudanca(antes)

    def test_rotas_vizinhas_nao_viram_escrita(self):
        """Só a rota exata escreve: as vizinhas dão 405 Allow: GET (POST) e o GET delas nunca apaga."""
        inserir(self.db, posicao=10)
        antes = estado(self.db)
        vizinhas = [f'/api/v1/ml/{MLB}', f'/api/v1/ml/{MLB}/anuncio-inativo/', f'/api/v1/ml/{MLB}/confirmar-preco',
                    '/api/v1/ml', '/api/v1/ml/', '/api/v1/ml/anuncio-inativo', f'/api/v1/amazon/{MLB}/anuncio-inativo',
                    f'/api/v1/shopee/{MLB}/anuncio-inativo', '/api/v1/ofertas', '/api/v1/categorias', '/api/v1/']
        for caminho in vizinhas:
            with self.subTest(caminho=caminho):
                st, hd, j = self.srv.pedir(caminho)
                self.assertEqual((st, hd.get('allow')), (405, 'GET'), j)
                st, hd, j = self.srv.pedir(caminho, metodo='GET')
                self.assertIn(st, (200, 400, 404), j)   # GET nunca vira 405 de POST nem apaga
        self.sem_mudanca(antes)

    def test_resposta_200_tem_so_o_contrato_e_sem_cors(self):
        inserir(self.db, posicao=10)
        st, hd, cp = bruto(self.srv.porta, requisicao('POST', ROTA, [self.srv.auth()], porta=self.srv.porta))
        self.assertEqual(st, 200)
        self.assertEqual(cp.decode(), OK)
        self.assertEqual(hd['content-type'], 'application/json; charset=utf-8')
        self.assertEqual(hd['content-length'], str(len(cp)))
        self.assertEqual(hd.get('cache-control'), 'no-store')
        self.assertEqual([k for k in hd if k.startswith('access-control-')], [])
        self.assertNotIn('set-cookie', hd)


# ------------------------------------------------------------------ API desligada
class TestApiDesligada(Base):
    COM_TOKEN = False

    def test_ca4_503_antes_do_401_e_nada_e_apagado(self):
        inserir(self.db, posicao=10)
        antes = estado(self.db)
        desligada = 'a API v1 está desligada: veja o motivo no log do servidor'
        for desc, extras, caminho, metodo in (
                ('sem cabeçalho', [], ROTA, 'POST'), ('com um token qualquer', ['Authorization: Bearer ' + 'a' * 43], ROTA, 'POST'),
                ('código inválido', ['Authorization: Bearer x'], '/api/v1/ml/xyz/anuncio-inativo', 'POST'),
                ('GET na rota', [], ROTA, 'GET'), ('rota vizinha', [], f'/api/v1/ml/{MLB}', 'POST'),
                ('com corpo', ['Content-Length: 2'], ROTA, 'POST')):
            with self.subTest(desc):
                st, hd, cp = bruto(self.srv.porta, requisicao(metodo, caminho, extras, porta=self.srv.porta,
                                                              corpo=b'{}' if 'Content-Length: 2' in extras else b''))
                self.assertEqual(st, 503)
                self.assertEqual(json.loads(cp), {'error': desligada})
                self.assertNotIn('www-authenticate', hd)
        self.sem_mudanca(antes)

    def test_ca4_host_e_navegador_vencem_o_503(self):
        antes = estado(self.db)
        st, _, cp = bruto(self.srv.porta, requisicao('POST', ROTA, host='evil.example'))
        self.assertEqual((st, json.loads(cp)['error']), (403, 'host não permitido'))
        for extra in ('Origin: http://localhost', 'Sec-Fetch-Site: same-origin'):
            st, _, cp = bruto(self.srv.porta, requisicao('POST', ROTA, [extra], porta=self.srv.porta))
            self.assertEqual((st, json.loads(cp)['error']), (403, 'a API v1 não aceita pedidos de navegador'))
        self.sem_mudanca(antes)


# ------------------------------------------------------------------ gravação: atomicidade, trava, concorrência
class TestGravacao(Base):

    def trigger(self, tabela='generos_manuais'):
        con = sqlite3.connect(self.db, timeout=30)
        try:
            con.execute(f"CREATE TRIGGER qa_falha BEFORE DELETE ON {tabela} BEGIN "
                        f"SELECT RAISE(ABORT, '{SEGREDO} {MLB}'); END")
            con.commit()
        finally:
            con.close()

    def test_falha_na_correcao_de_publico_desfaz_a_remocao_da_linha(self):
        """A linha de items sai primeiro e a correção depois: se a 2ª instrução falha, a 1ª volta (rollback)."""
        alvo = inserir(self.db, genero_manual='masculino', posicao=10)
        antes = estado(self.db)
        self.trigger('generos_manuais')
        st, hd, cp = bruto(self.srv.porta, requisicao('POST', ROTA, [self.srv.auth()], porta=self.srv.porta))
        self.assertEqual((st, json.loads(cp)), (500, {'error': 'erro interno na API v1'}))
        self.assertNotIn(SEGREDO.encode(), cp + str(hd).encode())
        self.sem_mudanca(antes)
        con = sqlite3.connect(self.db, timeout=30)
        con.execute('DROP TRIGGER qa_falha')
        con.commit()
        con.close()
        # a trava foi solta: o mesmo pedido agora funciona e apaga a linha e a correção
        st, _, cp = bruto(self.srv.porta, requisicao('POST', ROTA, [self.srv.auth()], porta=self.srv.porta))
        self.assertEqual((st, json.loads(cp)), (200, {'versao': 1, 'resultado': 'removido'}))
        itens, correcoes = estado(self.db)
        self.assertNotIn(alvo, [r[0] for r in itens])
        self.assertNotIn(alvo, [r[0] for r in correcoes])
        log = self.srv.saida()
        self.assertNotIn(SEGREDO, log)
        self.assertNotIn(MLB, log)
        self.assertRegex(log, r'"POST /api/v1/ml/\(id\)/anuncio-inativo HTTP/1\.[01]" anúncio inativo falhou: \w*Error')

    def test_falha_na_linha_de_items_tambem_nao_vaza_a_mensagem(self):
        inserir(self.db, genero_manual='masculino', posicao=10)
        antes = estado(self.db)
        self.trigger('items')
        st, hd, cp = bruto(self.srv.porta, requisicao('POST', ROTA, [self.srv.auth()], porta=self.srv.porta))
        self.assertEqual((st, json.loads(cp)), (500, {'error': 'erro interno na API v1'}))
        self.assertNotIn(SEGREDO, self.srv.saida())
        self.sem_mudanca(antes)

    def test_espera_a_trava_de_escrita_de_outra_conexao_e_apaga_depois(self):
        """Uma coleta em andamento (outra conexão em BEGIN IMMEDIATE) atrasa a remoção, não a perde nem dá 500."""
        inserir(self.db, genero_manual='masculino', posicao=10)
        outra = sqlite3.connect(self.db, timeout=30, isolation_level=None)
        outra.execute('BEGIN IMMEDIATE')
        resultado = {}

        def chamar():
            t0 = time.monotonic()
            resultado['r'] = bruto(self.srv.porta, requisicao('POST', ROTA, [self.srv.auth()], porta=self.srv.porta))
            resultado['t'] = time.monotonic() - t0
        th = threading.Thread(target=chamar)
        th.start()
        try:
            time.sleep(1.2)
            self.assertNotIn('r', resultado, 'respondeu com a trava de escrita de outra conexão ainda presa')
            self.assertEqual(ids_ml(self.db), [MLB])
        finally:
            outra.execute('COMMIT')
            outra.close()
        th.join(20)
        st, _, cp = resultado['r']
        self.assertEqual((st, json.loads(cp)), (200, {'versao': 1, 'resultado': 'removido'}))
        self.assertGreaterEqual(resultado['t'], 1.0)
        self.assertEqual(ids_ml(self.db), [])

    def test_concorrencia_dez_pedidos_para_o_mesmo_codigo_um_so_200(self):
        for rodada in range(3):
            codigo = f'MLB77700000{rodada}'
            inserir(self.db, item_id=codigo, genero_manual='feminino', posicao=10 + rodada)
            antes_outros = [r for r in estado(self.db)[0] if r[2] != codigo]
            barreira = threading.Barrier(10)
            saidas = []

            def chamar():
                barreira.wait()
                saidas.append(bruto(self.srv.porta, requisicao('POST', f'/api/v1/ml/{codigo}/anuncio-inativo',
                                                               [self.srv.auth()], porta=self.srv.porta)))
            ths = [threading.Thread(target=chamar) for _ in range(10)]
            for t in ths:
                t.start()
            for t in ths:
                t.join(30)
            with self.subTest(rodada=rodada):
                respostas = sorted((st, json.loads(cp).get('resultado') or json.loads(cp).get('error'))
                                   for st, _, cp in saidas)
                self.assertEqual(respostas, [(200, 'removido')] + [(404, SEM_OFERTA['error'])] * 9)
                self.assertEqual([r for r in estado(self.db)[0] if r[2] != codigo], antes_outros)

    def test_apagar_e_coletar_ao_mesmo_tempo_nunca_da_500(self):
        """Uma coleta regravando o mesmo item (POST /api/items) em paralelo com a remoção: nenhum 500."""
        codigo = 'MLB5550001'
        corpo = json.dumps({'items': [{'loja': 'ml', 'item_id': codigo, 'cat': 'Perfumes e Perfumaria',
                                       'url': 'https://meli.la/ZzZ', 'data': {'titulo': 'Perfume X', 'preco': 'R$ 9,90'}}]})
        status = []
        barreira = threading.Barrier(2)

        def coletar():
            barreira.wait()
            for _ in range(15):
                st, _, _ = self.srv.pedido_http('POST', '/api/items', {'Content-Type': 'application/json'}, corpo)
                status.append(('coleta', st))

        def apagar():
            barreira.wait()
            for _ in range(15):
                st, _, _ = self.srv.pedir(f'/api/v1/ml/{codigo}/anuncio-inativo')
                status.append(('apagar', st))
        ths = [threading.Thread(target=coletar), threading.Thread(target=apagar)]
        for t in ths:
            t.start()
        for t in ths:
            t.join(60)
        self.assertEqual(len(status), 30)
        self.assertEqual(sorted({s for k, s in status if k == 'coleta'}), [200])
        self.assertTrue({s for k, s in status if k == 'apagar'} <= {200, 404}, status)


# ------------------------------------------------------------------ efeito no resto da v1 e no site
class TestEfeitos(Base):

    def ofertas(self):
        st, _, j = self.srv.pedido_http('GET', '/api/v1/ofertas?limite=200', {'Authorization': f'Bearer {self.srv.token}'})
        self.assertEqual(st, 200, j)
        return j

    def categorias(self):
        st, _, j = self.srv.pedido_http('GET', '/api/v1/categorias', {'Authorization': f'Bearer {self.srv.token}'})
        self.assertEqual(st, 200, j)
        return j

    def test_ca4_a_oferta_some_da_lista_e_das_contagens_mas_a_amazon_com_o_mesmo_codigo_fica(self):
        agora = agora_texto()
        con = sqlite3.connect(self.db, timeout=30)
        con.execute('DELETE FROM items'); con.execute('DELETE FROM generos_manuais'); con.commit(); con.close()
        inserir(self.db, loja='ml', preco_em=agora, posicao=1)
        inserir(self.db, loja='amazon', preco_em=agora, posicao=2)
        inserir(self.db, loja='ml', item_id='MLB9990001', url='https://meli.la/Outra', preco_em=agora, posicao=3)
        antes = self.ofertas()
        self.assertEqual(sorted(o['chave'] for o in antes['ofertas']),
                         sorted([f'ml:{MLB}', f'amazon:{MLB}', 'ml:MLB9990001']))
        cats_antes = self.categorias()
        st, _, j = self.srv.pedir()
        self.assertEqual((st, j), (200, {'versao': 1, 'resultado': 'removido'}))
        depois = self.ofertas()
        self.assertEqual(sorted(o['chave'] for o in depois['ofertas']), sorted([f'amazon:{MLB}', 'ml:MLB9990001']))
        self.assertEqual(depois['total'], antes['total'] - 1)
        cats_depois = self.categorias()
        total = lambda c: sum(x['total'] for x in c['categorias']) if 'categorias' in c else None   # noqa: E731
        if total(cats_antes) is not None:
            self.assertEqual(total(cats_depois), total(cats_antes) - 1)
        else:   # formato inesperado: ao menos a resposta muda
            self.assertNotEqual(cats_depois, cats_antes)

    def test_envio_pendente_do_disparo_do_etiqueta_sobrevive_a_remocao_do_item(self):
        """O envio guarda mensagem, título e foto copiados: apagar o item não derruba a fila nem o histórico do
        disparo automático do Etiqueta (nada faz JOIN com items)."""
        alvo = inserir(self.db, posicao=10)
        con = sqlite3.connect(self.db, timeout=30)
        con.execute("INSERT INTO envios (regra_id, numero_id, item_pk, slot, status, mensagem, imagem, titulo, motivo, "
                    "transporte, criado_em) VALUES (1, 1, ?, '2026-11-11T09:00', 'pendente', 'Mensagem pronta', "
                    "'https://http2.mlstatic.com/D_teste.jpg', 'Perfume Teste 100ml', '', 'manual', ?)",
                    (alvo, ANTIGO))
        con.commit()
        con.close()
        self.assertEqual(self.srv.pedir()[0], 200)
        for rota in ('/api/disparo/fila', '/api/disparo/envios'):
            with self.subTest(rota=rota):
                st, _, j = self.srv.pedido_http('GET', rota)
                self.assertEqual(st, 200, j)
                lista = j if isinstance(j, list) else j.get('envios', j)
                self.assertEqual([e['titulo'] for e in lista], ['Perfume Teste 100ml'])

    def test_delete_do_site_segue_igual(self):
        """DELETE /api/items/<id> (origem local) apaga a linha e a correção; origem do ML não pode apagar."""
        alvo = inserir(self.db, genero_manual='masculino', posicao=10)
        antes_itens, antes_correcoes = estado(self.db)
        # origem do ML: DELETE não é permitido a ela
        st, _, j = self.srv.pedido_http('DELETE', f'/api/items/{alvo}', {'Origin': 'https://www.mercadolivre.com.br'})
        self.assertEqual((st, j), (403, {'error': 'origem não permitida'}))
        self.assertEqual(estado(self.db), (antes_itens, antes_correcoes))
        # sem Origin (curl local)
        st, _, j = self.srv.pedido_http('DELETE', f'/api/items/{alvo}')
        self.assertEqual((st, j), (200, {'ok': True}))
        itens, correcoes = estado(self.db)
        self.assertEqual(itens, [r for r in antes_itens if r[0] != alvo])
        self.assertEqual(correcoes, [r for r in antes_correcoes if r[0] != alvo])
        # inexistente: 200 como sempre; id gigante: 404; não numérico: 404
        st, _, j = self.srv.pedido_http('DELETE', '/api/items/987654')
        self.assertEqual((st, j), (200, {'ok': True}))
        self.assertEqual(self.srv.pedido_http('DELETE', f'/api/items/{2 ** 63}')[0], 404)
        self.assertEqual(self.srv.pedido_http('DELETE', '/api/items/abc')[0], 404)
        self.assertEqual(estado(self.db), (itens, correcoes))

    def test_delete_do_site_nao_exige_token_e_a_rota_nova_exige(self):
        """Mesmo apagando por dentro o mesmo código, a rota nova pede token; o DELETE do site segue sem (decisão antiga)."""
        alvo = inserir(self.db, item_id='MLB8880001', posicao=10)
        st, _, _ = self.srv.pedir('/api/v1/ml/MLB8880001/anuncio-inativo', com_token=False)
        self.assertEqual(st, 401)
        self.assertEqual(self.srv.pedido_http('DELETE', f'/api/items/{alvo}')[0], 200)

    def test_confirmar_preco_segue_com_o_mesmo_contrato(self):
        """A outra rota que grava não mudou: 404 sem a oferta, 404 de ASIN ruim, 400 com corpo, 405 Allow: POST."""
        asin = 'B0TESTE001'
        inserir(self.db, loja='amazon', item_id=asin, posicao=10)
        antes = estado(self.db)
        pedir = self.srv.pedir
        self.assertEqual(pedir('/api/v1/amazon/B0NAOEXIST/confirmar-preco')[0::2], (404, {'error': 'oferta da Amazon não encontrada'}))
        self.assertEqual(pedir('/api/v1/amazon/b0teste001/confirmar-preco')[0::2], (404, SEM_ROTA))
        self.assertEqual(pedir(f'/api/v1/amazon/{asin}/confirmar-preco', extras=['Content-Length: 2'], corpo=b'{}')[0::2], (400, SEM_CORPO))
        st, hd, j = pedir(f'/api/v1/amazon/{asin}/confirmar-preco', metodo='GET')
        self.assertEqual((st, hd.get('allow'), j), (405, 'POST', SO_POST))
        st, hd, j = pedir(f'/api/v1/amazon/{MLB}/anuncio-inativo')
        self.assertEqual((st, hd.get('allow')), (405, 'GET'))
        # a rota de confirmação nunca atende código do ML e a de anúncio inativo nunca atende ASIN
        self.assertEqual(pedir('/api/v1/ml/B0TESTE001/anuncio-inativo')[0::2], (404, SEM_ROTA))
        self.assertEqual(pedir(f'/api/v1/amazon/{MLB}/confirmar-preco')[0::2], (404, SEM_ROTA))
        self.sem_mudanca(antes)
        # com a oferta e a rede num proxy morto: 200 falha_rede e nada muda
        st, _, j = pedir(f'/api/v1/amazon/{asin}/confirmar-preco')
        self.assertEqual((st, j['resultado']), (200, 'falha_rede'))
        self.sem_mudanca(antes)

    def test_depois_de_apagar_a_coleta_reinsere_mas_so_existentes_nao(self):
        """Doc: a oferta só volta por uma coleta que a ache de novo; atualização (so_existentes) não insere.
        O id novo não herda a correção de público do antigo (AUTOINCREMENT)."""
        antigo = inserir(self.db, genero_manual='masculino', posicao=10)
        st, _, j = self.srv.pedir()
        self.assertEqual(st, 200)
        item = {'loja': 'ml', 'item_id': MLB, 'cat': 'Perfumes e Perfumaria', 'url': 'https://meli.la/NovoLink',
                'data': {'titulo': 'Perfume Teste 100ml', 'preco': 'R$ 90,00'}}
        cab = {'Content-Type': 'application/json'}
        st, _, j = self.srv.pedido_http('POST', '/api/items', cab, json.dumps({'items': [item], 'so_existentes': True}))
        self.assertEqual((st, j['ausente'], j['inserido']), (200, 1, 0))
        self.assertEqual(ids_ml(self.db), [])
        st, _, j = self.srv.pedido_http('POST', '/api/items', cab, json.dumps({'items': [item]}))
        self.assertEqual((st, j['inserido']), (200, 1))
        itens, correcoes = estado(self.db)
        novo = [r for r in itens if r[1] == 'ml'][0]
        self.assertNotEqual(novo[0], antigo)
        self.assertNotIn(novo[0], [r[0] for r in correcoes])
        self.assertNotIn(antigo, [r[0] for r in correcoes])
        # e a rota apaga de novo
        self.assertEqual(self.srv.pedir()[0], 200)


# ------------------------------------------------------------------ log
class TestLog(Base):

    def test_ca4_log_sem_codigo_nem_token_em_pedidos_normais_e_malformados(self):
        t = self.srv.token
        inserir(self.db, posicao=10)
        h = self.srv.auth()
        pedidos = [
            requisicao('POST', ROTA, [h], porta=self.srv.porta),
            requisicao('POST', f'{ROTA}?token={t}&x={MLB}', [h], porta=self.srv.porta),
            requisicao('POST', f'/api/v1/ml/{t}/anuncio-inativo', [h], porta=self.srv.porta),
            requisicao('POST', f'/api/v1/ml/MLB{t[:12]}/anuncio-inativo', [h], porta=self.srv.porta),
            requisicao('GET', ROTA, [h], porta=self.srv.porta),
            requisicao('TRACE', ROTA + f'?token={t}', [h], porta=self.srv.porta),
            requisicao('POST', ROTA, [], porta=self.srv.porta),
            requisicao('POST', ROTA, [h, 'Content-Length: 2'], corpo=b'{}', porta=self.srv.porta),
            requisicao('POST', f'/api/v1/ml/{MLB} extra/anuncio-inativo', [h], porta=self.srv.porta),
            f'POST {ROTA}?token={t}\r\n\r\n'.encode(),                       # HTTP/0.9
            f'POST {ROTA} HTTP/9.9\r\nHost: localhost:{self.srv.porta}\r\n{h}\r\n\r\n'.encode(),
            requisicao('POST', '/api/v1/ml/' + 'MLB1' * 20000 + '/anuncio-inativo', [h], porta=self.srv.porta),
            f'POST {ROTA} HTTP/1.1\r\nHost: localhost:{self.srv.porta}\r\n{h}\r\nX-Longo: {"a" * 70000}\r\n\r\n'.encode(),
        ]
        for dados in pedidos:
            bruto(self.srv.porta, dados)
        # o mesmo caminho sem MLB (corpo vazio) prova que a rota foi usada, e mais um 404 de oferta
        self.srv.pedir('/api/v1/ml/MLB1000000001/anuncio-inativo')
        saida = self.srv.saida()
        for segredo in (t, t[:12], MLB, MLB[3:], 'MLB1000000001', '1000000001'):
            self.assertNotIn(segredo, saida, f'apareceu no log: {segredo[:6]}...')
        self.assertIn('"POST /api/v1/ml/(id)/anuncio-inativo HTTP/1.1" 200', saida)
        self.assertIn('"POST /api/v1/ml/(id)/anuncio-inativo HTTP/1.1" 404', saida)
        self.assertIn('"POST /api/v1/ml/(id)/anuncio-inativo?(omitida) HTTP/1.1"', saida)


# ------------------------------------------------------------------ CA6: o contrato escrito contra o servidor
class TestContratoEscrito(Base):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with open(os.path.join(RAIZ_PROJETO, 'docs/produto/referencias/api-ofertas.md'), encoding='utf-8') as f:
            doc = f.read()
        inicio = doc.index('## `POST /api/v1/ml/<MLB>/anuncio-inativo`')
        fim = doc.index('\n## ', inicio + 5)
        cls.doc_geral = doc
        cls.doc_rota = doc[inicio:fim]
        with open(os.path.join(RAIZ_PROJETO, 'CLAUDE.md'), encoding='utf-8') as f:
            cls.claude = f.read()
        with open(os.path.join(RAIZ_PROJETO, 'README.md'), encoding='utf-8') as f:
            cls.readme = f.read()

    def test_ca6_cada_resposta_da_tabela_de_guardas_e_o_que_o_servidor_devolve(self):
        """Lê as frases da tabela do api-ofertas.md e confere cada uma contra uma resposta real."""
        linhas = [ln for ln in self.doc_rota.splitlines() if re.match(r'\| [1-9] \|', ln)]
        self.assertEqual(len(linhas), 9, 'a tabela de guardas da rota deveria ter 9 linhas')
        escrito = {}
        for ln in linhas:
            n, cond, resposta = [c.strip() for c in ln.strip('|').split('|')]
            escrito[int(n)] = resposta
        inserir(self.db, posicao=10)
        t = self.srv.token
        real = {}
        real[1] = self.srv.pedir(host='evil.example')[0::2]
        real[2] = self.srv.pedir(extras=['Origin: http://localhost'])[0::2]
        real[4] = self.srv.pedir(com_token=False)
        real[5] = self.srv.pedir(metodo='GET')
        real[6] = self.srv.pedir('/api/v1/ml/xyz/anuncio-inativo')[0::2]
        real[7] = self.srv.pedir(extras=['Content-Length: 2'], corpo=b'{}')[0::2]
        real[8] = self.srv.pedir('/api/v1/ml/MLB1000000001/anuncio-inativo')[0::2]
        real[9] = self.srv.pedir()
        self.assertIn('403', escrito[1]); self.assertIn(f'`{real[1][1]["error"]}`', escrito[1]); self.assertEqual(real[1][0], 403)
        self.assertIn('403', escrito[2]); self.assertIn(f'`{real[2][1]["error"]}`', escrito[2]); self.assertEqual(real[2][0], 403)
        self.assertEqual(real[4][0], 401); self.assertIn('401', escrito[4]); self.assertIn('WWW-Authenticate: Bearer', escrito[4])
        self.assertEqual(real[4][1].get('www-authenticate'), 'Bearer')
        self.assertEqual((real[5][0], real[5][1].get('allow')), (405, 'POST'))
        self.assertIn('405', escrito[5]); self.assertIn(f'`{real[5][2]["error"]}`', escrito[5]); self.assertIn('Allow: POST', escrito[5])
        self.assertEqual(real[6][0], 404); self.assertIn('404', escrito[6]); self.assertIn(f'`{real[6][1]["error"]}`', escrito[6])
        self.assertEqual(real[7][0], 400); self.assertIn('400', escrito[7]); self.assertIn(f'`{real[7][1]["error"]}`', escrito[7])
        self.assertEqual(real[8][0], 404); self.assertIn('404', escrito[8]); self.assertIn(f'`{real[8][1]["error"]}`', escrito[8])
        self.assertEqual(real[9][0], 200); self.assertIn('200', escrito[9])
        corpo_200 = real[9][2]
        self.assertIn(json.dumps(corpo_200), escrito[9])   # o texto do doc, byte a byte
        # a linha 3 (503) só aparece com a API desligada: a frase tem que ser a do servidor; conferida em TestApiDesligada

    def test_ca6_corpo_do_200_escrito_nos_tres_documentos_e_o_que_o_servidor_devolve(self):
        inserir(self.db, posicao=10)
        st, _, cp = bruto(self.srv.porta, requisicao('POST', ROTA, [self.srv.auth()], porta=self.srv.porta))
        self.assertEqual((st, cp.decode()), (200, OK))
        for nome, texto in (('api-ofertas.md', self.doc_rota), ('README.md', self.readme)):
            with self.subTest(nome):
                self.assertIn(OK, texto)

    def test_ca6_regras_de_formato_do_codigo_escritas_no_doc(self):
        self.assertIn('MLB[0-9]{6,20}', self.doc_rota)
        self.assertIn('6 a 20 dígitos', self.doc_rota)
        # o que o doc promete dar 404 dá 404 (ver TestCodigo); aqui só o limite numérico exato
        for n, esperado in ((5, 404), (21, 404)):
            self.assertEqual(self.srv.pedir(f'/api/v1/ml/MLB{"1" * n}/anuncio-inativo')[0], esperado)
        for n in (6, 20):
            self.assertEqual(self.srv.pedir(f'/api/v1/ml/MLB{"1" * n}/anuncio-inativo')[0], 404)   # válido, sem oferta
            self.assertEqual(self.srv.pedir(f'/api/v1/ml/MLB{"1" * n}/anuncio-inativo')[2], SEM_OFERTA)

    def test_ca6_claude_e_readme_nao_dizem_mais_que_ha_uma_unica_rota_que_grava(self):
        for nome, texto in (('CLAUDE.md', self.claude), ('README.md', self.readme), ('api-ofertas.md', self.doc_geral)):
            with self.subTest(nome):
                self.assertNotRegex(texto, r'(?i)(é|a) única rota( da v1)?( que grava)?')
                self.assertNotRegex(texto, r'(?i)única rota da v1 que grava')
                self.assertNotRegex(texto, r'(?i)a única rota que grava')
        self.assertIn('Duas rotas da v1 gravam', self.claude)
        self.assertIn('/api/v1/ml/<MLB>/anuncio-inativo', self.claude)
        self.assertIn('/api/v1/ml/<MLB>/anuncio-inativo', self.readme)
        self.assertIn('test_anuncio_inativo', self.claude)

    def test_ca6_log_documentado_e_o_log_real(self):
        for nome, texto in (('api-ofertas.md', self.doc_geral), ('README.md', self.readme), ('CLAUDE.md', self.claude)):
            with self.subTest(nome):
                self.assertTrue('ml/(id)/anuncio-inativo' in texto)
        inserir(self.db, posicao=10)
        self.srv.pedir()
        self.assertIn('"POST /api/v1/ml/(id)/anuncio-inativo HTTP/1.1" 200', self.srv.saida())

    def test_ca6_exemplo_do_curl_do_readme_usa_post_sem_corpo_e_a_mesma_rota(self):
        m = re.search(r'curl -s -X POST -H @api_cabecalho\.txt "http://localhost:8765(/api/v1/ml/<MLB>/anuncio-inativo)"',
                      self.readme)
        self.assertIsNotNone(m, 'o curl do README sumiu ou mudou')
        self.assertEqual(m.group(1).replace('<MLB>', MLB), ROTA)

    def test_ca6_doc_diz_que_a_rota_nao_tem_freio_e_nao_tem_freio(self):
        """Sem freio: 30 remoções seguidas funcionam sem 429."""
        self.assertIn('Sem freio', self.doc_rota)
        for i in range(30):
            inserir(self.db, item_id=f'MLB60000{i:03d}', posicao=10 + i)
        for i in range(30):
            self.assertEqual(self.srv.pedir(f'/api/v1/ml/MLB60000{i:03d}/anuncio-inativo')[0], 200)


if __name__ == '__main__':
    unittest.main()
