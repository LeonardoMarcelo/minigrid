output "como_inspecionar" {
  description = <<-FIM
    Como alcançar as três interfaces. Por TÚNEL, não por URL pública.

    O security group não abre porta nenhuma para a internet: o Consul não tem
    autenticação e a interface do RabbitMQ usa credencial de desenvolvimento,
    então deixá-los alcançáveis — mesmo restritos a uma lista de IPs — daria a
    um endereço comprometido leitura e escrita no estado das tarefas.

    O túnel do SSM autentica pelo IAM e trafega cifrado.
  FIM
  value = var.criar_instancias ? {
    painel = join(" ", [
      "aws ssm start-session --target ${module.computacao.id_instancia_nucleo}",
      "--document-name AWS-StartPortForwardingSession",
      "--parameters '{\"portNumber\":[\"8080\"],\"localPortNumber\":[\"8080\"]}'",
      "&& abra http://localhost:8080",
    ])
    consul = join(" ", [
      "aws ssm start-session --target ${module.computacao.id_instancia_nucleo}",
      "--document-name AWS-StartPortForwardingSession",
      "--parameters '{\"portNumber\":[\"8500\"],\"localPortNumber\":[\"8500\"]}'",
      "&& abra http://localhost:8500",
    ])
    rabbitmq = join(" ", [
      "aws ssm start-session --target ${module.computacao.id_instancia_nucleo}",
      "--document-name AWS-StartPortForwardingSession",
      "--parameters '{\"portNumber\":[\"15672\"],\"localPortNumber\":[\"15672\"]}'",
      "&& abra http://localhost:15672",
    ])
  } : null
}

output "instancias" {
  value = var.criar_instancias ? {
    nucleo = {
      id          = module.computacao.id_instancia_nucleo
      ip_publico  = module.computacao.ip_publico_nucleo
      ip_privado  = module.computacao.ip_privado_nucleo
      arquitetura = "x86_64"
    }
    graviton = {
      id          = module.computacao.id_instancia_graviton
      ip_publico  = module.computacao.ip_publico_graviton
      arquitetura = "aarch64"
    }
  } : null
}

output "ids_instancias" {
  description = "Consumido por ligar.sh, desligar.sh e o workflow de implantação"
  value       = module.computacao.ids_instancias
}

output "registro_ecr" {
  description = "Para `docker login` no CI"
  value       = module.registro.registro
}

output "urls_ecr" {
  value = module.registro.urls
}

output "alertas_de_orcamento" {
  description = "Valores em dólar em que o e-mail chega"
  value       = module.guardas.alertas_em_dolares
}

output "custo_por_hora_ligado" {
  description = "Taxa com as duas instâncias ligadas, para o README não precisar estimar"
  value       = var.criar_instancias ? "US$ 0,068/h (t3.medium 0,0416 + t4g.small 0,0168 + 2 IPv4 0,010)" : "US$ 0,00/h — nenhuma instância criada"
}

output "como_desligar" {
  value = "./scripts/desligar.sh  (ou o workflow desligar.yml)"
}
