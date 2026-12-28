# NixOS module for the desktop AI node (RTX 5050).
#
# Put this file and ai-node-busy.sh next to configuration.nix (or in your
# flake), add it to imports, and remove the old ./ollama-idle-switch.nix:
#   imports = [ ./ai-node-busy.nix ];
# then: sudo nixos-rebuild switch
{ config, lib, pkgs, ... }:

{
  # Docker with the NVIDIA GPU through CDI (compose.gpu-cdi.yaml).
  # Assumes the NVIDIA driver is set up (RTX 50xx: hardware.nvidia.open = true).
  virtualisation.docker.enable = true;
  virtualisation.docker.daemon.settings.features.cdi = lib.mkDefault true;
  hardware.nvidia-container-toolkit.enable = true;

  # The orchestrator on Management (192.168.1.110) reaches the node's brain (8766),
  # Wyoming TTS (10201) and Wyoming STT (10301).
  networking.firewall.allowedTCPPorts = [ 8766 10201 10301 ];

  # hosts/update-all.sh on the laptop updates this node over SSH
  # (add your laptop's key: ssh-copy-id <you>@192.168.1.90).
  services.openssh.enable = lib.mkDefault true;

  # Don't suspend while locked or at the login screen, or the desktop drops
  # out of the pool. Also turn off Settings > Power > Automatic Suspend.
  services.displayManager.gdm.autoSuspend = false;

  systemd.services.ai-node-busy = {
    description = "Tell the AI node when the desktop is busy";
    wantedBy = [ "multi-user.target" ];
    path = [ pkgs.systemd pkgs.procps pkgs.gawk pkgs.gnugrep pkgs.coreutils
             config.hardware.nvidia.package.bin ];   # nvidia-smi
    environment = {
      BUSY_WHEN_UNLOCKED = "1";   # "0": also use the GPU while you're on the desktop
      BUSY_GPU_MB = "3000";       # VRAM other programs may hold before it counts as busy
      BUSY_PROCESSES = "steamapps/common|gamescope";  # extended regex, "" for none
    };
    serviceConfig = {
      ExecStart = "${pkgs.bash}/bin/bash ${./ai-node-busy.sh}";
      StateDirectory = "ai-node";   # /var/lib/ai-node, mounted into the brain
      StateDirectoryMode = "0755";
      Restart = "always";
      RestartSec = 5;
    };
  };
}
