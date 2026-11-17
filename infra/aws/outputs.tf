output "api_url" {
  description = "Where final_test_remote.py sends the questions (the first boot builds the image: allow ~10 minutes)."
  value       = "http://${aws_instance.app.public_ip}"
}

output "instance_id" {
  description = "For `aws ec2 stop-instances` / `start-instances` (cold-start measurement)."
  value       = aws_instance.app.id
}
