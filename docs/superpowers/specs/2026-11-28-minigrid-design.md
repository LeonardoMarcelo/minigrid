# MiniGrid — Documento de Design

**Data:** 2026-11-28
**Diretório raiz:** `infra_sd/` (raiz do repositório)
**Repositório:** `github.com/LeonardoMarcelo/minigrid` — público
**Conta AWS:** <ID da conta — fora do repositório, ver .conta-aws>, região `us-east-1`
**Trabalho:** em grupo; os integrantes vão rodar o sistema
**Prazo:** 1 a 2 semanas
**Status:** aguardando aprovação

---

## 1. Intenção e motivo

Entregar o trabalho prático de Sistemas Distribuídos: um middleware de computação
em grade chamado **MiniGrid**, em que o usuário submete tarefas computacionais e
elas são distribuídas, executadas e acompanhadas em nós trabalhadores
heterogêneos e virtualizados, sem que o cliente saiba onde, em que máquina ou em
que ambiente virtual cada tarefa rodou.

O trabalho é avaliado por quatro artefatos (diagrama, relatório técnico, código +
receita de infraestrutura, vídeo de demonstração) e por sete blocos de requisitos
técnicos (A a G). O objetivo deste projeto é cobrir **100% deles**, de forma
verificável, com o menor número de peças móveis possível.

Duas restrições de contexto pesam em cada decisão daqui pra frente:

1. **O sistema não roda na máquina do aluno.** Ele roda na AWS, provisionada por
   Terraform, orquestrada por `docker compose` nas instâncias, com entrega
   automatizada por GitHub Actions. O motivo declarado: evitar dezenas de
   processos locais.
2. **O orçamento é US$ 50 de crédito.** Não é "barato de preferência" — é um
   teto rígido. Qualquer componente que cobre por hora precisa justificar sua
   existência, e precisa existir um caminho de uma linha para desligar tudo.

---

## 2. Objetivos, não-objetivos e anti-objetivos

### Objetivos

- Cobrir integralmente os requisitos A, B, C, D, E, F e G do enunciado, de modo
  que cada um possa ser apontado em um arquivo e demonstrado ao vivo.
- Produzir os quatro artefatos de entrega em estado de entrega, não de rascunho.
- Manter o custo total na AWS abaixo de US$ 15, com alarme antes disso.
- Deixar o sistema reproduzível por terceiros: `terraform apply` + `docker
  compose up` + um script, sem passo manual escondido.
- README profissional em repositório público, que explique o sistema a quem
  nunca viu o enunciado.

### Não-objetivos

Fora de escopo por decisão consciente, com a justificativa que vai para o
relatório:

- **Kubernetes / ECS.** O requisito G exige `docker compose up` com um único
  arquivo. Orquestrador gerenciado contraria a letra do requisito e, no caso do
  EKS, consumiria o crédito inteiro em rede.
- **Mobilidade forte.** O enunciado pede explicitamente mobilidade fraca
  (código + dados, instanciado no destino). Migrar pilha de execução e
  registradores entre `x86_64` e `aarch64` é tecnicamente impossível sem um
  interpretador comum, e o relatório vai dizer isso.
- **Migração de contêiner ou VM inteira (o bônus do enunciado).** CRIU não
  migra entre arquiteturas diferentes de processador, que é justamente a
  dimensão que este projeto escolheu demonstrar. Entra no relatório como
  limitação explicada, não como entrega.
- **Alta disponibilidade do serviço de nomes.** O Consul roda como servidor
  único. O requisito F pede réplicas do *coordenador*, não do serviço de nomes.
  O relatório declara esse ponto único de falha em vez de esconder.
- **TLS mútuo, autenticação, autorização.** Rede fechada por Security Group.
- **Autoscaling, balanceador de carga, banco de dados gerenciado.**

### Anti-objetivos

O que tornaria o projeto um fracasso mesmo funcionando:

- Instância ligada esquecida consumindo o crédito até o fim.
- Qualquer recurso AWS cobrado por hora que não apareça no `custo.sh`.
- Segredo estático (chave de acesso AWS, senha) versionado no repositório.
- Um requisito "cumprido" que não dê para demonstrar no vídeo.
- Transparência de localização fingida: cliente com endereço de trabalhador ou
  de coordenador escrito em arquivo de configuração.

---

## 3. Restrições

| Restrição | Origem | Consequência no design |
|---|---|---|
| Um único `docker-compose.yml` | Requisito G | Arquivo único com *profiles*, não um por host |
| `docker compose up` tem de funcionar | Requisito G | Nenhum componente obrigatório fora do compose, exceto o worker JVM (que o próprio requisito manda ser iniciado por script) |
| Pelo menos dois tipos de virtualização | Requisito D | Contêiner (obrigatório) + JVM como máquina virtual de processo |
| Pelo menos um nó em arquitetura diferente | Requisito D | EC2 Graviton (`aarch64`) ao lado de EC2 x86 (`x86_64`) |
| Coordenador com ≥ 2 réplicas e eleição automática | Requisito F | Dois contêineres coordenadores + lock de sessão no Consul |
| Filas persistentes | Requisito C | RabbitMQ com filas `durable` e mensagens `delivery_mode=2` |
| Estados divulgados em publicação/assinatura | Requisito C | Exchange `topic` separada das filas de trabalho |
| US$ 50 de crédito | Conta do aluno | Zero NAT Gateway, zero balanceador, zero EKS; instâncias desligáveis por workflow |
| Python no núcleo, Java só na JVM | Escolha do aluno | `grpcio`, `pika`, `python-consul2`; JDK apenas no worker de VM de processo |
| 1 a 2 semanas | Prazo declarado | Sem bônus de migração de contêiner; painel funcional mas simples |
| Repositório público | Escolha do aluno | `user-data` pode clonar sem credencial; runners ARM nativos do GitHub ficam disponíveis de graça |
| Trabalho em grupo com vários operadores | Escolha do aluno | SG aceita uma **lista** de IPs; README com seção de onboarding; `terraform apply` restrito a um operador por causa do state compartilhado |
| Máquina de desenvolvimento é Apple Silicon (`darwin_arm64`) | Verificado em 28/11/2026 | No profile `local`, quem é emulado é o **amd64**, não o arm64 — ARM é o nativo ali |

### 3.1 Ambiente verificado em 28/11/2026

| Item | Valor |
|---|---|
| Conta AWS | <ID da conta — fora do repositório, ver .conta-aws>, identidade administrativa própria, credencial local funcionando |
| Região | `us-east-1` (mais barata, tem Graviton, e é a já usada no `infra_devops`) |
| GitHub | usuário `LeonardoMarcelo`, token com escopos `repo` e `workflow` |
| Terraform local | 1.17.2 — a mesma versão que o CI vai fixar |
| Docker local | 29.8.2, Compose v5.5.0 (suporta profiles e `deploy.resources.limits` fora de Swarm) |
| Arquitetura da máquina do aluno | `arm64` (Apple Silicon) |

---

## 4. Abordagens consideradas

Três caminhos foram colocados lado a lado antes de escolher.

### Caminho A — Dois EC2, ARM nativo (**escolhido**)

Uma instância `t3.medium` (`x86_64`) com o núcleo do sistema, e uma `t4g.small`
(Graviton, `aarch64`) com um trabalhador. Imagens multi-arquitetura construídas
no CI e publicadas no ECR; entrega por SSM Run Command.

*A favor:* heterogeneidade de processador real, verificável com `uname -m`, sem
emulação. Duas máquinas de verdade tornam o sistema genuinamente distribuído. O
requisito G ("o sistema deve funcionar normalmente mesmo antes de esse
trabalhador se registrar, absorvendo-o assim que ele aparecer") vira uma cena
literal de vídeo: sobe a primeira instância, submete tarefas, depois liga a
segunda e filma o Consul absorvendo o nó novo. O Graviton é mais barato por hora
que o x86 equivalente.

*Contra:* dois hosts para orquestrar, e o compose com profiles exige um parágrafo
de justificativa no relatório quanto à leitura literal do requisito G.

### Caminho B — Um EC2, ARM emulado por QEMU

Uma única `t3.medium`, com um serviço do compose declarando
`platform: linux/arm64` e rodando sob `qemu-user-static`/`binfmt_misc`.

*A favor:* cumpre o requisito G ao pé da letra — um arquivo, um comando, uma
máquina. Terraform muito menor. Custo pela metade. O enunciado cita "ARM
emulado" como exemplo válido, então é inatacável do ponto de vista formal. E a
lentidão da emulação (5 a 20 vezes) alimenta de graça a comparação de custo de
inicialização que o requisito D pede.

*Contra:* "nós trabalhadores heterogêneos e virtualizados" fica fraco no vídeo —
é tudo a mesma máquina, o mesmo kernel, o mesmo hardware. Migração entre
arquiteturas perde o sentido demonstrativo.

### Caminho C — Dois EC2 com ECS ou EKS

*Descartado.* Contraria o requisito G e, no caso do EKS, três NAT Gateways
custariam cerca de US$ 96 por mês só de rede — mais que o crédito inteiro.

### Decisão

**Caminho A**, com um detalhe do Caminho B incorporado: um trabalhador com
arquitetura emulada por QEMU permanece no mesmo `docker-compose.yml` sob o
profile `local`. Custa quatro linhas de YAML e rende duas coisas —
desenvolvimento na máquina do aluno sem acender nada na AWS, e uma linha extra
na tabela de comparação de ambientes do relatório (arquitetura nativa contra
arquitetura traduzida instrução a instrução).

Como a máquina de desenvolvimento é Apple Silicon, o serviço emulado do profile
`local` declara `platform: linux/amd64` — ali o ARM é o nativo e o x86 é o
traduzido. Na AWS a relação se inverte, e é justamente esse contraste que o
relatório usa para mostrar que o custo da emulação é da tradução de instruções,
não de uma arquitetura em particular.

---

## 5. Decisões de tecnologia

Decididas por mim, com o motivo que vai para o relatório. Todas revisáveis.

| Papel | Escolha | Motivo |
|---|---|---|
| RPC cliente ↔ coordenador | **gRPC** (protobuf, HTTP/2 sobre TCP) | Interface declarada em IDL (`.proto`), empacotamento binário gerado por ferramenta, e *server-streaming* nativo — que é exatamente o mecanismo de notificação assíncrona que o requisito B pede. Com REST seria preciso inventar polling ou SSE à mão. |
| Mensageria | **RabbitMQ** | Citado no enunciado; filas duráveis, confirmação de publicação, `ack` manual com `requeue` (base da migração), exchange `topic` para publicação/assinatura e interface web que rende imagem de vídeo. |
| Serviço de nomes e coordenação | **Consul** | Resolve registro de serviços *e* eleição de líder com a mesma ferramenta (sessão + lock em KV), tem KV para checkpoints e tem interface web — o etcd não tem UI, e o ZooKeeper exigiria código de receita bem maior. |
| Armazenamento de blobs | **`rclone serve s3`** (um contêiner) | Entradas e resultados binários (imagens) precisam ser alcançáveis pelos dois hosts. O KV do Consul tem limite de 512 KB; mensagem AMQP com imagem dentro é má prática. Compatível com S3, e mantém o sistema portátil para `docker compose up` em qualquer máquina. <br><br>**Esta linha dizia MinIO até 28/11/2026**, quando o repositório `minio/minio` foi retirado do Docker Hub (404) e o `quay.io/minio/minio` passou a exigir autenticação. Avaliados SeaweedFS (~700 MB, configuração zero) e Garage (27 MB, mas exige layout, chave e balde antes de aceitar escrita, e a imagem é distroless, sem shell para rodar o init). Escolhido rclone: 125 MB, amd64 e arm64, sobe usável em um comando sem contêiner de inicialização. Limite conhecido: `serve s3` não implementa multipart completo — irrelevante para objetos pequenos. Consequência de design que ficou: o código fala S3 por `boto3` com `endpoint_url` configurável, então trocar de armazém, ou apontar para o S3 real da AWS, é mudança de variável de ambiente. |
| Checkpoints | **Consul KV** | São pequenos e textuais por decisão de design (ver §7-E). Um contêiner a menos que usar Redis. |
| Programa legado encapsulado | **ImageMagick `convert`** | Programa de linha de comando real, pré-existente, e processamento de imagem é o primeiro exemplo citado pelo próprio enunciado. O resultado é visual, o que ajuda no vídeo. |
| Linguagem do núcleo | **Python 3.12** | Cliente, middleware, coordenador, trabalhador conteinerizado, painel. |
| Linguagem da VM de processo | **Java 21 (JDK Temurin)** | Único lugar onde Java aparece; é a própria JVM que cumpre o requisito de "máquina virtual de processo". |
| Painel de monitoramento | **FastAPI + SSE** | Assina a exchange de eventos e repassa ao navegador. Sem framework de frontend: uma página, HTML e JavaScript puro. |
| Infraestrutura | **Terraform 1.17.2** | Mesma versão do projeto `infra_devops` do aluno, para CI e máquina local baterem. |
| Autenticação do CI na AWS | **OIDC** (sem chave estática) | Padrão já estabelecido no `infra_devops`; o script `configurar-oidc.sh` é reaproveitável. |
| Entrega nas instâncias | **AWS SSM Run Command** | Sem SSH, sem par de chaves, sem porta 22 aberta. O runner do GitHub assume a role por OIDC e manda o comando. |

---

## 6. Arquitetura

### 6.1 Topologia física

```
                      ┌──────────────── sua máquina ────────────────┐
                      │  terraform  ·  gh  ·  túnel SSM (opcional)  │
                      └────────────────────┬────────────────────────┘
                                           │
        ┌──────────────────────────────── AWS us-east-1 ────────────────────────────────┐
        │  VPC 10.0.0.0/16  ·  subnet pública 10.0.1.0/24  ·  sem NAT Gateway           │
        │                                                                               │
        │  EC2-A   t3.medium   x86_64              EC2-B   t4g.small   aarch64          │
        │  ┌──────────────────────────────┐        ┌──────────────────────────────┐     │
        │  │ docker compose up -d         │        │ docker compose               │     │
        │  │                              │        │   --profile arm up -d        │     │
        │  │  consul            :8500 ◄───┼────────┼─ trabalhador-arm64           │     │
        │  │  rabbitmq     :5672 :15672◄──┼────────┼─   (contêiner, aarch64)      │     │
        │  │  armazem           :9000 ◄───┼────────┼─                             │     │
        │  │  coordenador-1     :50051    │        │ ./scripts/iniciar-worker-    │     │
        │  │  coordenador-2     :50051    │        │     jvm.sh   (no host) ──────┼──┐  │
        │  │  trabalhador-amd64           │        │  worker-jvm (máquina virtual │  │  │
        │  │  painel            :8080     │        │   de processo, fora do       │  │  │
        │  │  cliente (docker run)        │        │   contêiner)                 │  │  │
        │  └──────────────────────────────┘        └──────────────────────────────┘  │  │
        │                   ▲                                                       │  │
        │                   └───────────────────────────────────────────────────────┘  │
        │  ECR (imagens multi-arch)   ·   S3 (state do Terraform)   ·   AWS Budgets     │
        └──────────────────────────────────────────────────────────────────────────────┘
```

O Security Group tem três regras: portas de inspeção (8500, 15672, 8080) abertas
apenas para o seu IP; tráfego interno liberado entre as duas instâncias por
auto-referência ao próprio grupo; e nada mais. A porta 22 fica fechada — o acesso
administrativo é via SSM Session Manager.

### 6.2 Camadas lógicas

```
┌─────────────────────────────────────────────────────────────┐
│ APLICAÇÃO     cliente.py  ·  painel web                     │
│               conhece apenas: submeter / estado / resultado │
├─────────────────────────────────────────────────────────────┤
│ MIDDLEWARE    minigrid.middleware                           │
│   MiniGridCliente ... fachada: a interface uniforme         │
│   descoberta ......... resolve o líder no serviço de nomes  │
│   interceptadores .... tempo de resposta e origem           │
│   mensageria ......... publicação, consumo, assinatura      │
│   wrapper_cli ........ programa legado como serviço         │
│   checkpoints ........ salvar e retomar                     │
├─────────────────────────────────────────────────────────────┤
│ TRANSPORTE    gRPC/HTTP-2 (TCP 50051) · AMQP 0-9-1 (TCP 5672)│
│               HTTP (Consul 8500, armazém 9000) · pipes POSIX  │
├─────────────────────────────────────────────────────────────┤
│ SO / AMBIENTE Linux + namespaces + cgroups v2 (contêiner)   │
│   VIRTUAL     JVM (máquina virtual de processo)             │
│               hardware x86_64 e aarch64                     │
└─────────────────────────────────────────────────────────────┘
```

### 6.3 Caminho de uma tarefa

```
cliente                coordenador-líder         RabbitMQ              trabalhador
  │                          │                       │                      │
  │─ Submeter (gRPC) ───────►│                       │                      │
  │  [interceptador: t0]     │─ publica (durável) ──►│                      │
  │◄─ id_tarefa ─────────────│                       │                      │
  │  [interceptador: t1-t0]  │─ evento "recebida" ──►│ (exchange topic)     │
  │                          │                       │                      │
  │─ Acompanhar (stream) ───►│                       │─ entrega (prefetch 1)►│
  │                          │                       │                      │─ baixa código+dados
  │◄══ "em_execucao" ════════│◄═ assina eventos ═════│◄─ evento ────────────│
  │                          │                       │                      │─ executa em blocos
  │                          │                       │                      │─ checkpoint → Consul KV
  │◄══ "concluida" ══════════│◄══════════════════════│◄─ evento ────────────│─ ack
  │                          │                       │                      │
  │─ ObterResultado ────────►│── busca no armazém      │                      │
  │◄─ bytes ─────────────────│                       │                      │
```

---

## 7. Como cada requisito é cumprido

### A — Camada de middleware

O pacote `minigrid/middleware/` é a camada. A aplicação cliente só conhece a
fachada `MiniGridCliente`, com quatro operações:

```python
class MiniGridCliente:
    def submeter(self, tarefa: Tarefa) -> str: ...  # devolve id, não bloqueia
    def consultar_estado(self, id_tarefa: str) -> Estado: ...
    def obter_resultado(self, id_tarefa: str) -> bytes: ...
    def acompanhar(self, id_tarefa: str) -> Iterator[Evento]: ...
```

Nenhum endereço de trabalhador e nenhuma contagem de trabalhadores atravessa
essa fronteira. O cliente recebe apenas o endereço do serviço de nomes; tudo o
mais é resolvido dentro do middleware.

**Transparências oferecidas** (vão nomeadas no relatório):

| Transparência | Como é obtida |
|---|---|
| Acesso | A mesma chamada `submeter` serve tarefa Python, tarefa JVM e programa legado; o cliente não muda nada entre elas |
| Localização | O endereço do coordenador vem do Consul em tempo de chamada; o do trabalhador nunca existe (trabalhadores não escutam porta alguma — são consumidores AMQP) |
| Migração | Uma tarefa que troca de nó mantém o mesmo `id_tarefa` e o mesmo fluxo de eventos; o cliente observa um evento `migrada` e o progresso continuar, nada mais |
| Falhas | Queda de trabalhador vira reentrega; queda de coordenador vira nova resolução de nome e nova tentativa, dentro do SDK |
| Replicação | O cliente não sabe que existem dois coordenadores |

**Interceptador** (`interceptadores.py`): `grpc.ServerInterceptor` no coordenador
e `UnaryUnaryClientInterceptor` no cliente. Captura **todas** as chamadas e
registra, em log estruturado JSON e em métrica exposta ao painel: método, origem
(`context.peer()`), instante de início, tempo de resposta em milissegundos,
código de status e `id_tarefa` quando houver. O painel tem uma aba que lista as
últimas chamadas com seu tempo — é a prova visual do interceptador no vídeo.

**Wrapper** (`wrapper_cli.py`): encapsula o `convert` do ImageMagick como um
serviço MiniGrid. Traduz um descritor de tarefa em `argv`, executa por
`subprocess` com limite de tempo, captura `stdout`, `stderr` e código de saída, e
mapeia o resultado para o mesmo `ResultadoTarefa` de qualquer outra tarefa. O
serviço é anunciado em `minigrid/catalogo/imagem-convert` no Consul, ao lado dos
serviços nativos — o cliente não distingue um do outro.

### B — Comunicação cliente ↔ coordenador

Interface em `api/minigrid.proto`:

```protobuf
service MiniGrid {
  rpc Submeter(PedidoSubmissao)      returns (RespostaSubmissao);   // assíncrona
  rpc ConsultarEstado(Identificador) returns (EstadoTarefa);        // síncrona
  rpc ObterResultado(Identificador)  returns (ResultadoTarefa);     // síncrona
  rpc Acompanhar(Identificador)      returns (stream EventoTarefa); // notificação
  rpc ListarTrabalhadores(Vazio)     returns (ListaTrabalhadores);  // para o painel
}
```

O relatório explica: a interface é declarada em IDL; `grpcio-tools` gera os stubs
de cliente e servidor; o empacotamento dos parâmetros é feito por **Protocol
Buffers**, codificação binária com campos numerados, o que dá compatibilidade
para frente e para trás sem renegociar contrato; o transporte é HTTP/2 sobre TCP,
com multiplexação de várias chamadas em uma conexão.

**A operação assíncrona** é `Submeter`: publica na fila e devolve `id_tarefa`
imediatamente, sem esperar execução. A **notificação** é `Acompanhar`, um
*server-streaming* que empurra cada mudança de estado até o estado terminal. O
coordenador alimenta esse stream a partir da sua assinatura na exchange de
eventos.

### C — Comunicação orientada a mensagens

**Filas de trabalho** (persistentes). Exchange `minigrid.tarefas`, tipo `direct`.
Chave de roteamento `<runtime>.<afinidade>`:

| Fila (durável) | Chave | Consumidores |
|---|---|---|
| `minigrid.tarefas.python.qualquer` | `python.qualquer` | trabalhador-amd64, trabalhador-arm64 |
| `minigrid.tarefas.python.arm64` | `python.arm64` | trabalhador-arm64 |
| `minigrid.tarefas.jvm.qualquer` | `jvm.qualquer` | worker-jvm |
| `minigrid.tarefas.legado.qualquer` | `legado.qualquer` | trabalhador-amd64, trabalhador-arm64 |

Filas `durable=true`, mensagens `delivery_mode=2`, publicação com *publisher
confirms*, consumo com `prefetch=1` e `ack` manual. Consequência direta, e
demonstrável no vídeo: submeter uma tarefa com afinidade `arm64` enquanto a
EC2-B está desligada deixa a mensagem **esperando na fila**; ao ligar a
instância, ela é consumida. É o desacoplamento no tempo exigido pelo requisito.

**Publicação e assinatura** de estados. Exchange `minigrid.eventos`, tipo
`topic`. Chave `tarefa.<id_tarefa>.<estado>`, com os cinco estados do enunciado:
`recebida`, `em_execucao`, `concluida`, `migrada`, `falhou`. Assinantes, cada um
com sua própria fila exclusiva e `auto_delete`:

- os dois coordenadores, que materializam o estado no Consul KV (ligação `tarefa.#`);
- o painel de monitoramento (`tarefa.#`);
- cada stream `Acompanhar` aberto por um cliente (`tarefa.<id>.#`).

Vários clientes podem acompanhar a mesma tarefa simultaneamente, que é o ponto
do modelo.

**Classificação dos fluxos** — tabela que vai inteira para o relatório:

| # | Fluxo | Tecnologia | Sincronismo | Persistência | Granularidade |
|---|---|---|---|---|---|
| 1 | cliente → coordenador: `Submeter` | gRPC unário | assíncrona | transiente | discreta |
| 2 | cliente → coordenador: `ConsultarEstado`, `ObterResultado` | gRPC unário | síncrona | transiente | discreta |
| 3 | coordenador → cliente: `Acompanhar` | gRPC server-streaming | assíncrona | transiente | fluxo |
| 4 | coordenador → fila de tarefas | AMQP, fila durável | assíncrona | **persistente** | discreta |
| 5 | fila → trabalhador | AMQP, `ack` manual | assíncrona | **persistente** | discreta |
| 6 | trabalhador → exchange de eventos | AMQP, publicação/assinatura | assíncrona | transiente (por decisão) | discreta |
| 7 | exchange → painel | AMQP, assinatura | assíncrona | transiente | fluxo |
| 8 | trabalhador → armazém de blobs (entrada e resultado) | HTTP / S3 | síncrona | **persistente** | fluxo |
| 9 | trabalhador → Consul KV (checkpoint) | HTTP | síncrona | **persistente** | discreta |
| 10 | trabalhador → Consul (registro, TTL) | HTTP | síncrona | persistente enquanto a sessão vive | discreta |
| 11 | coordenador ↔ Consul (lock de liderança) | HTTP, *blocking query* | síncrona bloqueante | **persistente** | discreta |
| 12 | wrapper → ImageMagick | pipe POSIX | síncrona | transiente | fluxo |

### D — Virtualização e heterogeneidade

Três ambientes de execução, dois tipos de virtualização mais uma arquitetura
distinta:

**1. Contêiner (obrigatório).** `Dockerfile` declarativo e multi-estágio por
componente. Limites no `docker-compose.yml`:

```yaml
deploy:
  resources:
    limits:       { cpus: "0.50", memory: 512M }
    reservations: { cpus: "0.25", memory: 256M }
pids_limit: 128
```

Isolamento por namespaces (`pid`, `net`, `mnt`, `uts`, `ipc`), contabilidade e
teto por cgroups v2, sistema de arquivos em camadas por overlayfs. **Interface
imitada:** as chamadas de sistema do Linux — o contêiner não emula nada, usa o
kernel do hospedeiro e apenas restringe a visão dos recursos.

**2. Máquina virtual de processo (JVM).** O `worker-jvm`, em Java 21, roda
**no host** da EC2 (fora do Docker), iniciado por
`scripts/iniciar-worker-jvm.sh`. Recebe a tarefa como **bytecode** (um `.jar` em
base64 na mensagem) mais os dados, carrega com um `URLClassLoader` dedicado,
executa em thread própria com `-Xmx256m` e limite de tempo, e descarta o
ClassLoader ao terminar. **Interface imitada:** um conjunto de instruções
abstrato (bytecode da JVM) e a biblioteca padrão `java.lang` — o mesmo `.jar`
roda em `x86_64` e `aarch64` sem recompilar, que é o argumento do relatório
sobre migração entre ambientes heterogêneos.

**3. Arquitetura de processador diferente.** A EC2-B é Graviton, `aarch64`
nativo; a EC2-A é `x86_64`. Sem emulação. Os trabalhadores reportam
`platform.machine()` no registro no Consul e em cada evento, então a diferença
aparece no painel e no log.

**Quarto ambiente, só para o profile `local` e para a tabela:** contêiner
`amd64` sob `qemu-user-static` na máquina Apple Silicon do aluno.
**Interface imitada:** o conjunto de instruções x86-64, traduzido instrução a
instrução.

O script `scripts/medir-ambientes.sh` mede e preenche esta tabela, que vai para o
relatório com números reais em vez de estimativas:

| Ambiente | Interface imitada | Inicialização | Isolamento |
|---|---|---|---|
| Contêiner Docker, amd64 nativo (EC2-A) | chamadas de sistema Linux | medir | namespaces + cgroups; kernel compartilhado |
| Contêiner Docker, arm64 nativo (EC2-B, Graviton) | chamadas de sistema Linux | medir | idem |
| Contêiner amd64 sob QEMU em host arm64 (Mac) | conjunto de instruções x86-64 | medir | idem, mais tradução binária |
| JVM no host | bytecode JVM + biblioteca padrão | medir | ClassLoader e teto de heap; compartilha SO e sistema de arquivos |

O script mede, para cada ambiente: tempo até o processo estar pronto para
consumir da fila (inicialização), e tempo de uma tarefa `monte_carlo_pi` de
tamanho fixo (execução). A mesma tarefa nos quatro ambientes dá uma comparação
honesta.

### E — Migração de código

**Mobilidade fraca.** A mensagem de tarefa carrega o código junto com os dados:

```json
{
  "id_tarefa": "...",
  "runtime": "python | jvm | legado",
  "afinidade": "qualquer | amd64 | arm64",
  "codigo": "<fonte Python ou .jar em base64>",
  "ponto_de_entrada": "executar",
  "entrada": { "uri": "s3://minigrid/entradas/<id>", "ou_inline": "..." },
  "checkpoint": null
}
```

O trabalhador recebe, instancia e executa no seu ambiente virtual. Nada de
estado de execução viaja — só código, dados e o último checkpoint.

**Contrato de tarefa checkpointável.** Toda tarefa expõe:

```python
def executar(entrada, checkpoint, salvar_checkpoint) -> resultado
```

Ela trabalha em blocos e chama `salvar_checkpoint(estado)` entre blocos. Ao ser
retomada, recebe o último `checkpoint` em vez de `None` e continua de lá.
Tarefas de exemplo: `monte_carlo_pi` (blocos de 100 mil amostras),
`contar_primos` (faixas), `converter_lote` (lista de arquivos já processados,
via wrapper legado).

O `monte_carlo_pi` guarda a **semente** e o índice do bloco no checkpoint, e
deriva a semente de cada bloco como `semente_base + indice_bloco`. Sem isso, uma
tarefa migrada daria um resultado diferente da mesma tarefa não migrada, e a
demonstração ficaria ambígua — assim o resultado é determinístico e idêntico
independentemente de quantas vezes a tarefa trocou de nó.

**Onde o checkpoint mora.** Consul KV, em `minigrid/checkpoints/<id_tarefa>`:

```json
{ "estado": { ... }, "progresso": 0.42, "instante": "...",
  "trabalhador": "trabalhador-arm64-ip-10-0-1-37", "arquitetura": "aarch64" }
```

**Como a migração entre arquiteturas heterogêneas é tratada** — a decisão mais
importante desta seção, e o parágrafo mais valioso do relatório: o campo
`estado` é **JSON textual e opaco ao middleware**. Nada dependente de
arquitetura entra nele. Proibidos: serialização binária nativa da linguagem
(tanto a do Python quanto a de objetos Java), ponteiros, descritores de arquivo,
`float` em representação binária (usa-se `repr` decimal), qualquer coisa
sensível a ordem de bytes ou a tamanho de palavra. É essa disciplina — e só ela —
que permite um checkpoint escrito por um trabalhador `aarch64` ser retomado por
um `x86_64`.

**Três gatilhos de migração, todos demonstráveis:**

1. **Desligamento ordenado.** `SIGTERM` no trabalhador: ele salva checkpoint,
   publica `migrada`, devolve a mensagem com `basic_nack(requeue=True)` e sai. A
   mensagem volta à fila com a referência do checkpoint; outro trabalhador pega e
   retoma.
2. **Falha abrupta.** `docker kill`: o canal AMQP cai e o RabbitMQ reenfileira a
   mensagem não confirmada automaticamente. A verificação TTL no Consul expira e
   o trabalhador é removido do registro. O coordenador líder, vendo uma tarefa
   `em_execucao` cujo trabalhador desapareceu, publica `migrada`.
3. **Sobrecarga.** O trabalhador observa `os.getloadavg()` e a pressão de CPU do
   seu cgroup; acima do limiar configurado, devolve a tarefa em andamento à fila
   com checkpoint e publica `migrada`.

**Recursos locais a reestabelecer no destino** — o enunciado pede isso
explicitamente, e o relatório vai listar: o diretório temporário de trabalho é
recriado; a entrada é rebaixada do armazém pela URI (é por isso que entrada grande
não viaja na mensagem); a conexão AMQP e o canal são novos; a sessão Consul e a
verificação TTL são do trabalhador de destino, não do de origem; o `.jar` é
recarregado em um `ClassLoader` novo; qualquer arquivo parcial do `convert` é
descartado e o lote recomeça do último arquivo confirmado no checkpoint. Nada de
descritor de arquivo ou conexão atravessa a migração — e isso é uma propriedade
do design, não uma limitação acidental.

**Idempotência.** O resultado é escrito em `s3://minigrid/resultados/<id>`,
com o mesmo nome; reexecução de bloco sobrescreve em vez de duplicar.

### F — Nomeação e coordenação

**Registro de trabalhadores.** Nenhum trabalhador tem endereço fixo — na
verdade, nenhum escuta porta alguma: todos são consumidores AMQP. Ao iniciar,
cada um faz `PUT /v1/agent/service/register`:

```json
{ "Name": "trabalhador",
  "ID": "trabalhador-<hostname>-<arquitetura>",
  "Meta": { "arquitetura": "aarch64", "ambiente": "conteiner",
            "runtimes": "python,legado", "cpus": "2", "memoria_mb": "512" },
  "Check": { "CheckID": "ttl-<ID>", "TTL": "15s",
             "DeregisterCriticalServiceAfter": "30s" } }
```

O trabalhador bate `PUT /v1/agent/check/pass/ttl-<ID>` a cada 5 segundos. Se
morrer, a verificação vai a `critical` em 15 s e o serviço é removido em 45 s.

**Eleição de líder.** Cada coordenador cria uma sessão Consul
(`TTL=10s`, `Behavior=release`, `LockDelay=2s`) e tenta
`PUT /v1/kv/minigrid/lider?acquire=<sessao>`. Os **dois** se registram em Consul
como serviço `coordenador`; o que ganha o lock escreve o próprio endereço em
`minigrid/lider/endereco` e acrescenta a tag `lider` ao seu registro — é a tag,
e não o registro, que muda na eleição. O perdedor fica em uma *blocking query*
sobre a chave `minigrid/lider` e adquire o lock no instante em que ele é
liberado. Quando o líder morre, a sessão expira pelo TTL, o lock é liberado e o
standby assume.

**O prazo real, medido e não estimado:** o Consul NÃO invalida uma sessão no
TTL exato — ele aplica até o DOBRO do TTL como margem de segurança, e só então
começa a contar o `LockDelay`. Medido nesta implementação, com TTL de 10 s e
`LockDelay` de 5 s, o standby assumiu após **25,1 segundos**. Decompondo com
TTL 10 s e `LockDelay` 2 s: o Consul **liberou** o lock em 20,1 s (= 2x o TTL)
e a nova sessão **tomou** em 22,2 s (+ `LockDelay`). Esses 22,2 s são o piso
imposto pelo Consul.

O failover ponta a ponta medido na eleição real é de **25,5 segundos**, e o
teste `test_standby_assume_quando_o_lider_cai` falha se passar de 30. A
primeira versão do laço de disputa levava 33,8 s: depois de o lock ser
liberado, a aquisição ainda falhava por causa do `LockDelay`, e a consulta
bloqueante seguinte esperava a janela inteira de 10 s antes de tentar de novo.
Encurtar essa janela para 2 s eliminou os ~8 s desperdiçados. Esta seção prometia "no máximo 15 s + 5 s = 20 s" antes de alguém
medir; o número estava errado por ignorar a margem do Consul.

Desligamento ORDENADO é outra história: o coordenador que sai libera o lock
explicitamente e o standby assume em segundos, sem pagar TTL nenhum — há teste
com TTL de 30 s que prova justamente isso. O coordenador não-líder continua escutando gRPC, mas responde
`FAILED_PRECONDITION` informando o endereço do líder.

**Como o cliente acha o coordenador sem saber o endereço.** O SDK consulta
`GET /v1/health/service/coordenador?passing&tag=lider`, abre o canal gRPC para o
endereço devolvido e guarda em cache. Em `UNAVAILABLE` ou
`FAILED_PRECONDITION`, invalida o cache, reconsulta e tenta de novo, com recuo
exponencial. É isso que dá transparência de localização e de falhas ao mesmo
tempo.

**Estrutura de chaves no Consul** — vai para o relatório como está:

```
minigrid/
  lider                        lock de liderança (sessão TTL 15 s, release)
  lider/endereco               ex.: coordenador-1:50051
  tarefas/<id>/estado          recebida | em_execucao | concluida | migrada | falhou
  tarefas/<id>/metadados       JSON: submissão, trabalhador atual, tentativas
  checkpoints/<id>             JSON opaco (ver §7-E)
  catalogo/<servico>           metadados dos serviços, inclusive o wrapper legado
```

**Por que o estado das tarefas vive no Consul KV e não na memória do
coordenador:** porque é o que faz a eleição ser útil. O novo líder encontra todo
o estado já materializado e continua de onde o anterior parou, sem perder
tarefa. Os dois coordenadores assinam a exchange de eventos continuamente; só o
líder escalona e atende RPC.

### G — Empacotamento e execução coordenada

Um único `docker-compose.yml` na raiz de `infra_sd/`, com profiles:

| Comando | Onde | O que sobe |
|---|---|---|
| `docker compose up -d` | EC2-A | consul, rabbitmq, armazem, coordenador-1, coordenador-2, trabalhador-amd64, painel |
| `docker compose --profile arm up -d` | EC2-B | trabalhador-arm64 |
| `docker compose --profile local up -d` | máquina do aluno | tudo, mais o trabalhador arm64 emulado por QEMU |
| `./scripts/iniciar-worker-jvm.sh` | EC2-A ou EC2-B | worker-jvm no host, fora de contêiner |

O requisito "o sistema deve funcionar normalmente mesmo antes de esse trabalhador
se registrar, absorvendo-o assim que ele aparecer" é propriedade do design, não
um caso especial: trabalhadores são consumidores de fila, e o sistema nunca
consulta uma lista de trabalhadores para decidir se aceita uma tarefa. Tarefa com
afinidade `qualquer` submetida com só um trabalhador vivo é executada por ele;
quando o worker JVM ou o nó ARM aparece, ele simplesmente começa a consumir, e o
painel passa a mostrá-lo.

---

## 8. Infraestrutura, CI/CD e controle de custo

### 8.1 Terraform

```
infra_sd/terraform/
  environments/demo/   main.tf  variables.tf  outputs.tf  providers.tf
                       versions.tf  backend.tf  terraform.tfvars
  modules/
    rede/              VPC, subnet pública, IGW, tabela de rotas, Security Group
    computacao/        EC2-A (t3.medium), EC2-B (t4g.small), instance profile, user-data
    registro/          repositórios ECR
    guardas/           AWS Budgets com alertas, alarme CloudWatch
```

Backend S3 em configuração parcial — `bucket` e `key` por `-backend-config` a
partir dos secrets, `encrypt = true`, `use_lockfile = true` — exatamente o padrão
já usado no `infra_devops`. O bucket é criado uma vez por
`scripts/criar-backend.sh`.

**Ordem de bootstrap.** O primeiro ciclo é local, porque a pipeline depende de
coisas que ainda não existem: `scripts/criar-backend.sh` (bucket de state),
`scripts/configurar-oidc.sh` (provedor OIDC e role que o GitHub vai assumir),
e então o primeiro `terraform apply` da máquina do aluno. A partir daí todo
`apply` passa pelo workflow, com aprovação manual. O README diz isso em duas
linhas, na ordem.

**AMI.** Amazon Linux 2023, resolvida em tempo de `plan` pelo parâmetro público
do SSM (`/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64`
e a variante `-arm64`), em vez de ID fixo — ID de AMI varia por região e
envelhece.

**Security Group e o grupo de trabalho.** As portas de inspeção (8500 do Consul,
15672 do RabbitMQ, 8080 do painel) são abertas para uma **lista** de CIDRs,
`var.ips_permitidos`, com um `/32` por integrante do grupo. Ninguém precisa de
`0.0.0.0/0`, e acrescentar um colega é uma linha no `terraform.tfvars`.

`user-data` da EC2-A: instala Docker e o plugin compose, clona o repositório
público, faz login no ECR e roda `docker compose up -d`. Na EC2-B, o mesmo mais
o JDK 21, e escreve um `.env` com o IP privado da EC2-A (vindo de output do
Terraform), seguido de `docker compose --profile arm up -d`.

Instance profile com `AmazonSSMManagedInstanceCore` e
`AmazonEC2ContainerRegistryReadOnly`. Nada além disso.

**Como o cliente é executado.** Caminho principal:
`docker compose run --rm cliente submeter ...` na EC2-A, via SSM Session
Manager — o cliente fica na mesma rede do compose e resolve o coordenador pelo
Consul normalmente. Caminho alternativo, documentado no README para quem quiser
rodar do próprio laptop: um túnel
`aws ssm start-session --document-name AWS-StartPortForwardingSession` para as
portas 8500 e 50051. O caminho principal é o do vídeo, por ser o que não
depende de rede de ninguém.

### 8.2 GitHub Actions

| Workflow | Disparo | O que faz |
|---|---|---|
| `validar.yml` | pull request | `ruff`, `pytest` (unitários, sem AWS), `terraform fmt -check` e `validate`, `docker buildx build` sem push |
| `imagens.yml` | push em `main` | `buildx` multi-arquitetura (`linux/amd64,linux/arm64`) e push no ECR, tag = SHA e `latest` |
| `infra.yml` | reutilizável | `plan` em PR com comentário; `apply` em `main` com GitHub Environment e aprovação manual |
| `implantar.yml` | após `imagens.yml` | `aws ssm send-command` nas duas instâncias: `git pull && docker compose pull && docker compose up -d` com o profile certo em cada uma |
| `desligar.yml` | manual | `aws ec2 stop-instances` nas duas — o freio de mão do crédito |
| `destruir.yml` | manual | `terraform destroy` |

Autenticação só por OIDC; nenhum segredo de longa duração. Para o build ARM,
usar o runner nativo `ubuntu-24.04-arm` (gratuito em repositório público) e cair
para `buildx` com QEMU se ele não estiver disponível.

### 8.3 Custo e guardas

| Item | Taxa | Observação |
|---|---|---|
| EC2-A `t3.medium` | US$ 0,0416/h | só quando ligada |
| EC2-B `t4g.small` | US$ 0,0168/h | só quando ligada |
| 2 IPv4 públicos | US$ 0,010/h | cobrado desde 2024, mesmo em instância ligada |
| EBS 2 × 20 GB gp3 | US$ 3,20/mês | **cobrado com a instância desligada** |
| ECR, S3, Budgets | < US$ 0,20/mês | desprezível |
| **Com tudo ligado** | **US$ 0,068/h** | |

Cem horas de uso ao longo de duas semanas, mais o EBS do período: **cerca de
US$ 10 a 12** dos US$ 50. A margem é confortável — desde que as instâncias não
fiquem ligadas. As duas ligadas 24 horas por dia durante um mês custam US$ 49,
ou seja, o crédito inteiro. Daí as guardas:

- AWS Budgets com alertas em US$ 10, US$ 25 e US$ 40 para o e-mail do aluno.
- `scripts/custo.sh` adaptado do `infra_devops`: taxa de consumo no momento.
- `scripts/ligar.sh` e `scripts/desligar.sh`, mais o workflow `desligar.yml`.
- Aviso no topo do README, antes de qualquer instrução de uso.

---

## 9. Estrutura do repositório

```
infra_sd/
  README.md                   documentação profissional do sistema
  RELATORIO.md                relatório técnico de implementação
  docker-compose.yml          único, com profiles arm e local
  .env.exemplo
  api/minigrid.proto
  minigrid/
    middleware/               cliente, descoberta, interceptadores, mensageria,
                              wrapper_cli, checkpoints, transporte
    coordenador/              servidor gRPC, eleição, escalonador, materialização
    trabalhador/              consumidor AMQP, execução, registro, heartbeat
    painel/                   FastAPI + SSE
    tarefas_exemplo/          monte_carlo_pi, contar_primos, converter_lote
    cliente.py                aplicação de linha de comando
  worker-jvm/                 projeto Java 21 (Maven) + tarefas .jar de exemplo
  docker/                     Dockerfile por componente
  terraform/                  ver §8.1
  scripts/                    criar-backend.sh, configurar-oidc.sh, preflight.sh,
                              iniciar-worker-jvm.sh, ligar.sh, desligar.sh,
                              custo.sh, medir-ambientes.sh, demo.sh,
                              empacotar-entrega.sh
  diagrama/                   arquitetura.mmd, fluxo-tarefa.mmd, exportados em .png
  docs/                       VIDEO.md (roteiro), decisões, este documento
  tests/
  .github/workflows/
```

---

## 10. Artefatos de entrega

**Diagrama de arquitetura.** Mermaid versionado (`diagrama/*.mmd`) mais PNG
exportado, no padrão que o aluno já usa no `infra_devops`. Precisa evidenciar: as
quatro camadas, o caminho da tarefa do RPC até a fila e o trabalhador, o serviço
de nomes, as duas réplicas do coordenador e o tipo de virtualização de cada nó.

**README profissional.** Explica o sistema a quem nunca viu o enunciado: o que
o MiniGrid faz, a arquitetura em um diagrama, a interface do middleware, como
subir local (`docker compose --profile local up -d`) e como subir na AWS. Como o
trabalho é em grupo e os integrantes vão rodar, tem uma seção de **onboarding**
com: credenciais que cada um precisa (usuário IAM próprio ou credencial
compartilhada, acesso ao repositório, IP a acrescentar em `ips_permitidos`), o
aviso de que **apenas um operador roda `terraform apply`** porque o state no S3
é compartilhado e o lock recusa dois applies simultâneos, e o aviso de custo —
este último no topo do arquivo, antes de qualquer instrução.

**Relatório técnico.** `RELATORIO.md` em Markdown versionado, exportado para PDF
com capa simples (sem exigência ABNT). O enunciado pede "documento objetivo", e
é isso que ele vai ser: seções mapeadas uma a uma ao que o enunciado pede —
interface do middleware e
transparências; frameworks de comunicação e motivo da escolha; classificação dos
doze fluxos; comparação dos ambientes de virtualização com números medidos;
estratégia de checkpoint e migração, incluindo a disciplina de serialização
neutra e os recursos locais reestabelecidos; configuração do Consul (chaves,
TTL, eleição); bibliotecas utilizadas com versão.

**Código e receita de infraestrutura.** Tudo em `infra_sd/`, repositório público,
`docker-compose.yml` pronto para execução imediata, scripts e README.

**Vídeo.** `docs/VIDEO.md` traz o roteiro das cinco cenas exigidas, para não
faltar nada na gravação:

1. Inicialização e registro: `terraform apply`, `docker compose up -d`, UI do
   Consul mostrando os trabalhadores aparecendo.
2. Submissão por RPC e passagem pela fila: `cliente submeter`, id devolvido na
   hora, mensagem visível na UI do RabbitMQ, painel indo de `recebida` a
   `em_execucao`.
3. Execução nos dois tipos de ambiente: tarefa no contêiner `x86_64`, tarefa no
   contêiner `aarch64` (com `uname -m` no log) e tarefa no worker JVM.
4. Migração: `docker stop` no trabalhador que está executando; painel mostra
   `migrada`; a tarefa retoma em outro nó **do checkpoint**, com o progresso não
   voltando a zero — e, no caso mais forte, cruzando de `aarch64` para `x86_64`.
5. Eleição: `docker stop coordenador-1`; o lock no Consul é liberado;
   `coordenador-2` assume em cerca de 25 segundos — o número medido, não os 20
   que este documento prometia antes de a medição existir (ver a seção do prazo
   de failover: o Consul aplica até o dobro do TTL antes de invalidar a sessão);
   o cliente continua submetendo sem reconfigurar nada.

O `scripts/demo.sh` executa os passos 2 a 5 em sequência, para a gravação sair
limpa sem digitação ao vivo.

---

## 11. Riscos e mitigações

| Risco | Mitigação |
|---|---|
| Instância esquecida ligada come o crédito | Budgets em 10/25/40, `desligar.yml`, aviso no topo do README |
| `deploy.resources.limits` não aplicar em compose fora de Swarm | Verificar na primeira entrega com `docker inspect` e leitura do cgroup; se falhar, usar `cpus:` e `mem_limit:` no nível do serviço |
| TTL de sessão curto causa eleição oscilante | Medido: TTL 10 s (mínimo do Consul) com `LockDelay` de 2 s dá failover de ~22 s sem oscilação; há teste provando que o líder vivo NÃO é destituído após 12 s |
| Build `arm64` lento no CI | Runner `ubuntu-24.04-arm` nativo; `buildx` com QEMU apenas como alternativa, e só no push |
| Checkpoint com dado dependente de arquitetura passa sem ser notado | Teste automatizado que escreve o checkpoint em uma arquitetura e o retoma na outra, rodando em matriz `linux/amd64` × `linux/arm64` no `validar.yml`; JSON estrito, serialização binária nativa proibida por revisão |
| `t3.medium` não aguentar a pilha | Estimativa de 1,1 GB contra 4 GB disponíveis; se faltar, o painel é o primeiro a sair |
| Repositório público expondo algo | Nenhum segredo no repo por design; OIDC, secrets do GitHub e `.gitignore` cobrindo `.tfstate`, `.env` e `*.pem` |

---

## 12. O que fica a cargo de quem implementa

Decisões internas que não mudam o que é entregue:

- Nomes exatos de módulos, classes e assinaturas internas em Python e Java.
- Formato exato do descritor de tarefa além dos campos listados em §7-E.
- Tamanho dos blocos de iteração de cada tarefa de exemplo.
- Layout da página do painel.
- Divisão dos arquivos Terraform dentro de cada módulo.
- Se o painel usa SSE ou long polling.
- Estrutura do projeto Java (Maven ou Gradle; sugerido Maven pela simplicidade).

---

## 13. Ordem de construção sugerida

Cada etapa termina em algo demonstrável, para que o vídeo possa ser gravado por
partes se o prazo apertar.

1. Esqueleto do repositório, `.proto`, compose com Consul, RabbitMQ e o armazém de blobs
   subindo localmente.
2. Coordenador com gRPC e os quatro métodos; cliente de linha de comando;
   tarefa executando em um trabalhador conteinerizado. **Cobre A parcial, B, C.**
3. Interceptador e wrapper do ImageMagick. **Fecha A.**
4. Registro no Consul, descoberta pelo cliente, eleição entre dois
   coordenadores. **Fecha F.**
5. Checkpoint e os três gatilhos de migração. **Fecha E.**
6. Worker JVM e profile `local` com ARM emulado. **Cobre D parcialmente.**
7. Terraform, ECR, as duas instâncias, workflows do GitHub. **Fecha D com ARM
   nativo e fecha G.**
8. Painel, medições de ambiente, diagrama, relatório, roteiro e gravação do
   vídeo, `.zip` de entrega.
