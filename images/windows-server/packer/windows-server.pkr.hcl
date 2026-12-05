packer {
  required_version = ">= 1.15.0"
  required_plugins {
    qemu = {
      source  = "github.com/hashicorp/qemu"
      version = ">= 1.1.6"
    }
    windows-update = {
      source  = "github.com/rgl/windows-update"
      version = ">= 0.16.0"
    }
  }
}

variable "windows_version" {
  type        = string
  description = "Windows Server release, a key of ../versions.json"
  validation {
    condition     = can(regex("^[0-9]{4}$", var.windows_version))
    error_message = "The Windows version must be a release year such as 2022 or 2025."
  }
}

variable "image_name" {
  type        = string
  description = "install.wim image NAME to install, for example Windows Server 2025 SERVERDATACENTER"
}

variable "virtio_os" {
  type        = string
  description = "virtio-win driver directory for this release, for example 2k25"
}

variable "iso_url" {
  type        = string
  description = "Windows Server installation ISO path or URL"
}

variable "iso_checksum" {
  type        = string
  description = "Windows ISO checksum, including the sha256: prefix"
}

variable "virtio_win_directory" {
  type        = string
  description = "Absolute path to the extracted contents of a pinned virtio-win ISO"
}

variable "windows_password" {
  type      = string
  sensitive = true
  validation {
    condition     = length(var.windows_password) >= 14
    error_message = "The Windows password must contain at least 14 characters."
  }
}

variable "output_directory" {
  type    = string
  default = ""
}

variable "cpus" {
  type    = number
  default = 4
}

variable "memory" {
  type    = number
  default = 8192
}

variable "provisioning_scripts" {
  type        = list(string)
  default     = []
  description = "Optional project-owned PowerShell image layers, run after the shared VM preparation and before cleanup"
}

locals {
  name             = "windows-server-${var.windows_version}"
  output_directory = var.output_directory != "" ? var.output_directory : "output/${local.name}"
}

source "qemu" "windows_server" {
  accelerator      = "kvm"
  machine_type     = "pc"
  cpu_model        = "host"
  cpus             = var.cpus
  memory           = var.memory
  headless         = true
  boot_wait        = "2s"
  boot_command     = ["<enter>"]
  format           = "qcow2"
  disk_interface   = "ide"
  disk_size        = "80G"
  disk_compression = true
  net_device       = "e1000"
  iso_url          = var.iso_url
  iso_checksum     = var.iso_checksum
  output_directory = local.output_directory
  vm_name          = "${local.name}-labcontainers.qcow2"

  communicator   = "winrm"
  winrm_username = "Administrator"
  winrm_password = var.windows_password
  winrm_timeout  = "90m"
  winrm_use_ntlm = true
  winrm_no_proxy = true

  cd_label = "LABCONTAINERS"
  cd_content = {
    "Autounattend.xml" = templatefile("${path.root}/autounattend.xml.pkrtpl", {
      password   = var.windows_password
      image_name = var.image_name
    })
    "enable-winrm.ps1" = file("${path.root}/scripts/enable-winrm.ps1")
    "sysprep-unattend.xml" = templatefile("${path.root}/sysprep-unattend.xml.pkrtpl", {
      password = var.windows_password
    })
  }
  cd_files = ["${var.virtio_win_directory}/*"]

  shutdown_command = "C:\\Windows\\System32\\Sysprep\\Sysprep.exe /generalize /oobe /shutdown /mode:vm /unattend:C:\\Labcontainers\\sysprep-unattend.xml"
  shutdown_timeout = "30m"
}

build {
  name    = "labcontainers-windows-server"
  sources = ["source.qemu.windows_server"]

  # Updating at image-build time makes every test overlay both fast and
  # reproducible, and avoids the old first-L2Bridge crash on RTM media.
  provisioner "windows-update" {
    search_criteria = "IsInstalled=0"
    filters = [
      "exclude:$_.Title -like '*Preview*'",
      "include:$true",
    ]
    update_limit = 50
  }

  provisioner "powershell" {
    environment_vars = [
      "LABCONTAINERS_WINDOWS_VERSION=${var.windows_version}",
      "LABCONTAINERS_VIRTIO_OS=${var.virtio_os}",
    ]
    scripts = concat(
      ["${path.root}/scripts/prepare-image.ps1"],
      ["${path.root}/../../../pkg/windows/unattended_recovery.ps1"],
      var.provisioning_scripts,
      ["${path.root}/scripts/cleanup-image.ps1"],
    )
  }
}
