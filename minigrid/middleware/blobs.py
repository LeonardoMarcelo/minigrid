"""Armazém de blobs: entradas e resultados binários das tarefas.

Por que existe: o resultado de uma conversão de imagem tem megabytes, e os dois
hosts do sistema precisam alcançá-lo. O KV do Consul tem limite de 512 KB, e
imagem dentro de mensagem AMQP é má prática — a fila passaria a transportar
carga em vez de trabalho.

É também o que torna concreta a resposta do requisito E sobre quais recursos
locais precisam ser reestabelecidos no destino: o trabalhador que assume uma
tarefa migrada não herda arquivo nenhum do anterior, ele REBAIXA a entrada
daqui pela URI que vem no descritor.

Fala S3 por `boto3` com `endpoint_url` configurável. A implementação local é
`rclone serve s3`; esvaziar `S3_ENDPOINT` aponta tudo para o S3 real da AWS,
sem mudança de código. Essa indireção não é especulativa: o MinIO, escolha
original do documento de design, desapareceu do Docker Hub no meio da
implementação.
"""

import boto3
import botocore
import botocore.exceptions

ESQUEMA = "s3://"


class UriInvalida(Exception):
    """URI que não aponta para o balde deste armazém."""


class BlobNaoEncontrado(Exception):
    """A URI é válida, mas não existe objeto nela."""


class ArmazemBlobs:
    """Acesso de leitura e escrita ao balde de blobs do MiniGrid.

    Os caminhos usados pelo sistema são dois, e a escolha deles é deliberada:

        entradas/<id_tarefa>     dados de entrada grandes
        resultados/<id_tarefa>   resultado final

    `resultados/<id_tarefa>` é caminho FIXO, derivado só do identificador. É
    isso que faz a reentrega da mesma tarefa sobrescrever em vez de duplicar, e
    é a razão pela qual o sistema tolera a entrega "ao menos uma vez" do broker
    sem precisar de deduplicação.
    """

    def __init__(self, endpoint: str | None, chave: str, segredo: str, balde: str = "minigrid"):
        self.balde = balde
        self._s3 = boto3.client(
            "s3",
            # `endpoint_url=None` faz o boto3 usar o S3 real da AWS; é o
            # caminho de produção alternativo documentado no .env.exemplo.
            endpoint_url=endpoint or None,
            aws_access_key_id=chave,
            aws_secret_access_key=segredo,
            region_name="us-east-1",
            config=botocore.config.Config(
                # Endereçamento por caminho e não por subdomínio: implementação
                # local não tem DNS curinga por balde.
                s3={"addressing_style": "path"},
                retries={"max_attempts": 3, "mode": "standard"},
            ),
        )

    # -- ciclo de vida -----------------------------------------------------

    def garantir_balde(self) -> None:
        """Cria o balde se faltar. Idempotente; chamada ao subir cada componente."""
        try:
            self._s3.head_bucket(Bucket=self.balde)
        except botocore.exceptions.ClientError:
            self._s3.create_bucket(Bucket=self.balde)

    # -- leitura e escrita -------------------------------------------------

    def uri(self, caminho: str) -> str:
        return f"{ESQUEMA}{self.balde}/{caminho}"

    def _caminho_de(self, uri: str) -> str:
        """Extrai o caminho de uma URI, recusando o que não é deste armazém.

        Recusar em vez de tentar adivinhar: uma URI de outro balde é erro de
        configuração, e falhar aqui é mais barato que ler o objeto errado.
        """
        if not uri.startswith(ESQUEMA):
            raise UriInvalida(f"URI de blob tem de começar com {ESQUEMA!r}: {uri!r}")
        balde, _, caminho = uri[len(ESQUEMA) :].partition("/")
        if balde != self.balde:
            raise UriInvalida(
                f"URI aponta para o balde {balde!r}, mas este armazém é o {self.balde!r}: {uri!r}"
            )
        if not caminho:
            raise UriInvalida(f"URI sem caminho de objeto: {uri!r}")
        return caminho

    def gravar(self, caminho: str, conteudo: bytes, tipo: str) -> str:
        """Grava (ou sobrescreve) e devolve a URI."""
        self._s3.put_object(Bucket=self.balde, Key=caminho, Body=conteudo, ContentType=tipo)
        return self.uri(caminho)

    def ler(self, uri: str) -> bytes:
        caminho = self._caminho_de(uri)
        try:
            return self._s3.get_object(Bucket=self.balde, Key=caminho)["Body"].read()
        except botocore.exceptions.ClientError as erro:
            raise BlobNaoEncontrado(f"nada gravado em {uri!r}") from erro

    def existe(self, uri: str) -> bool:
        caminho = self._caminho_de(uri)
        try:
            self._s3.head_object(Bucket=self.balde, Key=caminho)
            return True
        except botocore.exceptions.ClientError:
            return False
