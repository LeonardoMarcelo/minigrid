output "ip_publico_nucleo" {
  value = try(aws_instance.nucleo[0].public_ip, null)
}
output "ip_privado_nucleo" {
  value = try(aws_instance.nucleo[0].private_ip, null)
}
output "ip_publico_graviton" {
  value = try(aws_instance.graviton[0].public_ip, null)
}
output "id_instancia_nucleo" {
  value = try(aws_instance.nucleo[0].id, null)
}
output "id_instancia_graviton" {
  value = try(aws_instance.graviton[0].id, null)
}
output "ids_instancias" {
  description = "Para os scripts de ligar, desligar e implantar"
  value       = compact([try(aws_instance.nucleo[0].id, ""), try(aws_instance.graviton[0].id, "")])
}

output "nome_role" {
  description = "Para o ambiente acrescentar políticas sem reabrir o módulo"
  value       = aws_iam_role.instancia.name
}
