output "urls" {
  description = "URL de cada repositório, para o CI e o user-data"
  value       = { for nome, repo in aws_ecr_repository.imagem : nome => repo.repository_url }
}

output "registro" {
  description = "Host do registro, para `docker login`"
  value       = split("/", values(aws_ecr_repository.imagem)[0].repository_url)[0]
}
