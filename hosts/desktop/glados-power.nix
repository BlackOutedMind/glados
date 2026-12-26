# NixOS module that lets GLaDOS turn this desktop on and off.
#
# Put this file next to configuration.nix (or in your flake), add it to imports, and fill in the two settings:
#   imports = [ ./glados-power.nix ];
#   glados.power = { interface = "enp5s0"; publicKey = "ssh-ed25519 AAAA... glados-power"; };
# then: sudo nixos-rebuild switch. The rest of the setup is in homeassistant/README.md.
{ config, lib, pkgs, ... }:

let
  cfg = config.glados.power;
  off = "${config.systemd.package}/bin/systemctl poweroff --no-block";
in
{
  options.glados.power = {
    interface = lib.mkOption {
      type = lib.types.str;
      description = "The wired network interface that listens for the wake signal.";
    };
    publicKey = lib.mkOption {
      type = lib.types.str;
      description = "Home Assistant's public key. It can shut this machine down, and nothing else.";
    };
  };

  config = {
    networking.interfaces.${cfg.interface}.wakeOnLan.enable = true;

    services.openssh.enable = true;
    users.groups.glados-power = { };
    users.users.glados-power = {
      isSystemUser = true;
      group = "glados-power";
      shell = pkgs.bashInteractive;   # sshd runs the command below through it
      # Whatever the other side asks for, only this runs.
      openssh.authorizedKeys.keys = [ ''restrict,command="/run/wrappers/bin/sudo -n ${off}" ${cfg.publicKey}'' ];
    };
    security.sudo.extraRules = [{
      users = [ "glados-power" ];
      commands = [{ command = off; options = [ "NOPASSWD" ]; }];
    }];
  };
}
