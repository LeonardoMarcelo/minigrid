# MiniGrid

Middleware para execução distribuída de tarefas computacionais em nós
heterogêneos e virtualizados.

O usuário submete uma tarefa e recebe um identificador. Não sabe — e não tem
como saber — em que máquina ela vai rodar, em que arquitetura de processador,
nem em que ambiente virtual. Se o nó que a estava executando for desligado, ela
retoma em outro, de outra arquitetura, do ponto onde parou.

---

> ## ⚠️ Antes de tudo:
>
> As duas instâncias ligadas custam **US$ 0,068 por hora**. Ligadas 24 horas por
> dia durante um mês, consomem **US$ 49** — o crédito inteiro deste projeto.
>
> **Ao terminar de usar, sempre:**
> ```bash
> ./scripts/desligar.sh
> ```
>
> Existe também o workflow `Desligar` na aba Actions, com execução **diária
> automática às 03:00 UTC** como rede de segurança. E `./scripts/custo.sh`
> mostra a qualquer momento a taxa de consumo atual.
>
> O orçamento manda e-mail em US$ 10, US$ 25 e US$ 40.

---

## O que o sistema faz

```
┌─ APLICAÇÃO ────────── cliente de linha de comando · painel web
│                       conhece UM endereço: o serviço de nomes
├─ MIDDLEWARE ───────── fachada uniforme · descoberta · interceptadores
│                       mensageria · wrapper de programa legado · checkpoints
├─ TRANSPORTE ───────── gRPC/HTTP-2 · AMQP 0-9-1 · HTTP
└─ AMBIENTE VIRTUAL ─── contêineres (namespaces + cgroups)
                        JVM (máquina virtual de processo)
                        x86_64 e aarch64, sem emulação
```

![Arquitetura](diagrama/arquitetura.png)

A interface que a aplicação vê tem quatro operações, e o que ela **não** tem é
o ponto:

```python
class MiniGridCliente:
    def __init__(self, endereco_consul: str, tentativas: int = 5): ...

    def submeter(self, tarefa: Tarefa) -> str: ...  # devolve id, não bloqueia
    def consultar_estado(self, id_tarefa: str) -> Estado: ...
    def obter_resultado(self, id_tarefa: str) -> bytes: ...
    def acompanhar(self, id_tarefa: str) -> Iterator[Evento]: ...
```

Nenhum endereço de coordenador, nenhum de trabalhador, nenhuma contagem de nós.
Há um teste que verifica literalmente esses nomes de parâmetro — é a assinatura
que prova a transparência de localização, não a prosa deste arquivo.

---

## Como rodar na AWS

É assim que o sistema roda. Quatro passos, e o primeiro não gasta nada.

### 1. Conferir o ambiente

```bash
./scripts/preflight.sh
```

Somente leitura. Verifica Terraform 1.17.2, Docker, credencial da AWS na conta
certa, `gh` autenticado, e avisa se já há instância ligada.

### 2. Bootstrap, uma vez só

```bash
./scripts/criar-backend.sh      # bucket S3 do state, cifrado e versionado
./scripts/configurar-oidc.sh    # confiança GitHub ↔ AWS, sem chave estática

# Os quatro segredos. A conta é lida da credencial ativa, não escrita à mão:
# ID de conta não é credencial, mas em repositório público é ponto de partida
# para enumerar roles, então ele não aparece em arquivo nenhum daqui.
CONTA="$(aws sts get-caller-identity --query Account --output text)"

gh secret set AWS_BUCKET_NAME --body "minigrid-tfstate-${CONTA}"
gh secret set AWS_BUCKET_FILE --body "minigrid/demo/terraform.tfstate"
gh secret set AWS_ROLE_ARN    --body "arn:aws:iam::${CONTA}:role/minigrid-github-actions"
gh secret set EMAIL_ALERTA    --body "voce@exemplo.com"   # trocar pelo seu
```

O `EMAIL_ALERTA` é para onde os alertas de orçamento vão. Vai em *secret* e
não em `terraform.tfvars` por dois motivos: o repositório é público, e o
workflow `Infraestrutura` comenta o plano inteiro no pull request — a variável
é declarada `sensitive`, então o comentário mostra `(sensitive value)`.

> **Sem os segredos, nada falha vermelho.** Os workflows que tocam a AWS
> passam por uma porteira (`conta-configurada.yml`) que os **pula com um
> aviso** enquanto o `AWS_ROLE_ARN` não existir. Assim que ele existir, voltam
> a rodar sozinhos — não há nada para reverter depois.

Depois disto **nenhuma chave de acesso estática existe neste projeto**. O
GitHub emite um token de curta duração e a AWS o troca por credencial
temporária, que expira em uma hora. Isso importa porque este repositório é
público.

### 3. Infraestrutura

Um único valor é seu — o e-mail do alarme de orçamento — e ele vai num arquivo
**local**, que o `.gitignore` cobre:

```bash
cd terraform/environments/demo
echo 'email_alerta = "voce@exemplo.com"' > local.auto.tfvars
```

O Terraform carrega qualquer `*.auto.tfvars` sozinho. O arquivo versionado fica
sem o e-mail **de propósito**: endereço em repositório público vira alvo de
varredura. E a variável é obrigatória, porque sem ela o alarme não teria para
onde avisar — num crédito de US$ 50, é ele que fala antes da fatura.

> **Não informe `ips_permitidos`.** Ele existe, mas o padrão é a lista VAZIA, e
> é assim que deve ficar: nenhuma porta é aberta para a internet, e o acesso às
> interfaces é por túnel do SSM (ver o passo 4). O Consul não tem autenticação
> neste projeto — abrir a porta 8500, mesmo para um IP só, daria a um endereço
> comprometido escrita no estado das tarefas.
>
> Como efeito, nenhum IP de casa precisa virar segredo do GitHub nem aparecer
> no plano que o CI comenta em pull request público.

```bash
cd terraform/environments/demo
terraform init \
  -backend-config="bucket=$AWS_BUCKET_NAME" \
  -backend-config="key=$AWS_BUCKET_FILE" \
  -backend-config="region=us-east-1"

terraform apply                                  # gratuito: VPC, SG, ECR, orçamento
terraform apply -var="criar_instancias=true"     # acende as EC2 — começa a gastar
```

O primeiro `apply` cria só o que é gratuito e **arma as guardas de orçamento**.
O segundo acende as duas instâncias. A separação é deliberada: o alarme existe
antes de haver o que gastar.

### 4. Usar

O sistema já está no ar — o `user-data` rodou `docker compose up -d` sozinho.

```bash
./scripts/ligar.sh      # religa após desligamento e imprime os túneis prontos
```

**Não há URL pública, de propósito.** O security group não abre porta nenhuma
para a internet: o Consul não tem autenticação neste projeto e a interface do
RabbitMQ usa credencial de desenvolvimento, então deixá-los alcançáveis — mesmo
restritos a uma lista de IPs — daria a um endereço comprometido leitura e
escrita no estado das tarefas, nos checkpoints e no lock de liderança.

O acesso é por **túnel do SSM**, que autentica pelo IAM e trafega cifrado. Um
terminal por interface, deixando o comando rodando:

```bash
ID=<id-da-ec2-a>    # ./scripts/ligar.sh imprime

aws ssm start-session --target $ID --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["8080"],"localPortNumber":["8080"]}'   # painel
```

| Com o túnel aberto | Para quê |
|---|---|
| `http://localhost:8080` | painel: tarefas, trabalhadores, líder, chamadas interceptadas |
| `http://localhost:8500` | Consul: registro dos nós e lock de liderança |
| `http://localhost:15672` | RabbitMQ: as filas |

Submeter uma tarefa, de dentro da EC2-A:

```bash
aws ssm start-session --target <id-da-instancia>
sudo -i                 # o Session Manager entra como ssm-user, fora do grupo docker
cd /opt/minigrid

docker compose run --rm cliente submeter /tarefas/monte_carlo_pi.py \
  --entrada '{"amostras": 4000000, "semente": 7}'

docker compose run --rm cliente acompanhar <id>
docker compose run --rm cliente trabalhadores
```

### 5. O trabalhador na JVM

O requisito G exige que o ambiente virtual que **não** é contêiner seja
iniciado por script. Na EC2-B ele está instalado como serviço e **habilitado,
mas não iniciado** neste boot — a distinção importa: `enable` sem `--now`.

Por que não "desabilitado", como este README dizia antes: habilitado significa
que ele **sobe sozinho se a instância reiniciar**. Então, se você religar a
EC2-B entre o ensaio e a gravação, precisa de um `sudo systemctl stop
minigrid-worker-jvm` antes, ou a cena 3 — que depende de o sistema funcionar
*antes* de o worker existir — já estará com ele no ar.

```bash
sudo systemctl start minigrid-worker-jvm      # na EC2-B
# ou diretamente:
./scripts/iniciar-worker-jvm.sh
```

Submeta uma tarefa `--runtime jvm` **antes** de iniciá-lo: ela espera na fila
durável, e é absorvida no instante em que o worker aparece. Ninguém reconfigura
nada.

### 6. Desligar

```bash
./scripts/desligar.sh
./scripts/custo.sh --credito 50
```

---

## Para desenvolver

O `docker compose` local é o laboratório de teste, não o modo de execução do
sistema. Ele existe para o ciclo de testes rodar em segundos sem acender nada
na nuvem.

```bash
uv venv --python 3.12
uv pip install -e ".[dev]"
./scripts/gerar-stubs.sh

cp .env.exemplo .env
docker compose up -d --wait

.venv/bin/python -m pytest tests/ -q          # 225 testes
cd worker-jvm && mvn test                     # 54 testes Java
```

> **Uma execução por vez.** Os testes de integração compartilham o mesmo Consul
> e o mesmo RabbitMQ, e a limpeza de estado que uma execução faz entre testes
> destrói as sessões de outra que esteja rodando em paralelo. `pytest -n` quebra
> pelo mesmo motivo. No CI isso não acontece porque cada job tem os próprios
> `services`.

Ensaiar a demonstração:

```bash
./scripts/demo.sh                 # as cinco cenas, com pausas para narração
./scripts/demo.sh --cena 4        # só a migração
```

Comparar os ambientes de virtualização:

```bash
./scripts/medir-ambientes.sh      # a tabela do requisito D, com números
```

---

## Onboarding do grupo

Cada integrante precisa de:

1. **Acesso ao repositório** — é público, basta clonar.
2. **Credencial da AWS** na conta do grupo — o operador informa qual, por
   canal privado; o ID não está neste repositório porque ele é público. Peça
   um usuário IAM próprio; não compartilhem chave. Os scripts fixam a conta
   em `.conta-aws` no primeiro uso e recusam qualquer outra depois disso.
3. **Nada de IP.** As interfaces de inspeção não têm porta aberta: o acesso é
   por túnel do SSM, autenticado pelo IAM, e quem tem credencial na conta já
   consegue abrir. Ver o passo 4.

> ### Apenas UMA pessoa roda `terraform apply`
>
> O state fica no S3 e é compartilhado. O lock nativo recusa dois `apply`
> simultâneos — então o segundo falha, não corrompe. Mas combinem quem opera:
> dois `apply` alternados com `tfvars` diferentes ficam criando e destruindo os
> mesmos recursos, e isso gasta crédito à toa.
>
> Todos podem rodar `terraform plan`, os testes, o `demo.sh` e os scripts de
> inspeção.

---

## Onde cada requisito do enunciado está

| | Requisito | Arquivo | Prova |
|---|---|---|---|
| **A** | Camadas e interface uniforme | `minigrid/middleware/cliente.py` | `test_cliente.py::test_a_fachada_nao_recebe_endereco_*` |
| **A** | Interceptador (tempo + origem) | `minigrid/middleware/interceptadores.py` | `test_interceptadores.py` (11 testes) |
| **A** | Wrapper de programa legado | `minigrid/middleware/wrapper_cli.py` | `test_wrapper_cli.py::test_convert_reduz_uma_imagem_de_verdade` |
| **B** | RPC com IDL e empacotamento | `api/minigrid.proto` | `test_contrato.py` |
| **B** | Operação assíncrona + notificação | `servidor.py` → `Submeter`, `Acompanhar` | `test_coordenador.py::test_acompanhar_entrega_em_tempo_real_*` |
| **C** | Filas persistentes | `minigrid/middleware/mensageria.py` | `test_mensageria.py::test_tarefa_publicada_sem_nenhum_consumidor_*` |
| **C** | Publicação/assinatura de estados | exchange `minigrid.eventos` | `test_mensageria.py::test_evento_chega_a_todos_os_assinantes_*` |
| **D** | Contêiner com limites | `docker/Dockerfile.*`, `docker-compose.yml` | `deploy.resources.limits` |
| **D** | Máquina virtual de processo | `worker-jvm/` | `ExecutorBytecodeTest` (13 testes) |
| **D** | Arquitetura diferente | `terraform/modules/computacao` (t4g) | `test_checkpoint_cruzado.py::test_as_duas_arquiteturas_*` |
| **E** | Mobilidade fraca | `minigrid/trabalhador/executor.py` | `test_executor.py` |
| **E** | Checkpoint e migração | `consumidor.py`, `coordenador/vigia.py` | `test_migracao.py` (11 testes, 3 gatilhos) |
| **F** | Registro sem endereço fixo | `minigrid/middleware/descoberta.py` | `test_descoberta.py` |
| **F** | Duas réplicas com eleição | `minigrid/coordenador/eleicao.py` | `test_eleicao.py::test_standby_assume_quando_o_lider_cai` |
| **G** | Um `docker-compose.yml` | `docker-compose.yml` | `validar.yml` job `compose` |
| **G** | Script do ambiente não-contêiner | `scripts/iniciar-worker-jvm.sh` | `test_jvm_integracao.py` |

Cada linha da coluna "Prova" roda **a cada commit, nas duas arquiteturas** —
`x86_64` e `aarch64` nativo, em runners de verdade, com um passo que falha se
`uname -m` não bater. O job instala ImageMagick e constrói o `.jar` antes da
coleta justamente para que nenhuma dessas provas se transforme em teste pulado:
o pytest roda com `-rs`, que imprime nome e motivo de cada pulo, e há um passo
que **falha** se a verificação cruzada com a suíte Java tiver sido pulada.

Detalhes das decisões: [`RELATORIO.md`](RELATORIO.md).
Roteiro do vídeo: [`docs/VIDEO.md`](docs/VIDEO.md).

---

## Bibliotecas

| | Versão | Para quê |
|---|---|---|
| Python | 3.12 | cliente, middleware, coordenador, trabalhador, painel |
| grpcio, protobuf | 1.68+, 5.28+ | RPC e empacotamento (requisito B) |
| pika | 1.3+ | AMQP; usa `pika.Connection`, não `BlockingConnection` |
| requests | 2.32+ | API HTTP do Consul |
| boto3 | 1.35+ | armazém compatível com S3 |
| FastAPI, uvicorn, sse-starlette | — | painel com fluxo de eventos |
| Java | 21 (Temurin/Corretto) | trabalhador em máquina virtual de processo |
| amqp-client, jackson | 5.21, 2.17 | AMQP e JSON no lado JVM |
| Consul | 1.19 | serviço de nomes, eleição e KV (requisito F) |
| RabbitMQ | 3.13 | mensageria (requisito C) |
| rclone | `serve s3` | armazém de blobs |
| Terraform | 1.17.2 | infraestrutura |

---

## Licença

MIT. Trabalho acadêmico da disciplina de Sistemas Distribuídos.
