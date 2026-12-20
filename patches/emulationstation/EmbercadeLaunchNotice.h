#pragma once

#include <cstdio>
#include <fstream>
#include <string>

namespace EmbercadeLaunchNotice
{
enum class Reason {
    None, ShaderIncompatible, ShaderUnavailable,
    Game, Emulator, Core, Bios, Firmware, Busy, Controller, Config, Runtime, Failed,
    XeniaProfile, Backup
};

inline void clear(const char* path)
{
    if (path && *path)
        std::remove(path);
}

inline Reason consume(const char* path)
{
    if (!path || !*path)
        return Reason::None;
    char message[64] = {};
    bool valid = false;
    {
        std::ifstream input(path);
        valid = bool(input.getline(message, sizeof(message)));
    }
    clear(path);
    if (!valid)
        return Reason::None;
    if (std::string(message) == "shader-incompatible")
        return Reason::ShaderIncompatible;
    if (std::string(message) == "shader-unavailable")
        return Reason::ShaderUnavailable;
    if (std::string(message) == "start-game") return Reason::Game;
    if (std::string(message) == "start-emulator") return Reason::Emulator;
    if (std::string(message) == "start-core") return Reason::Core;
    if (std::string(message) == "start-bios") return Reason::Bios;
    if (std::string(message) == "start-firmware") return Reason::Firmware;
    if (std::string(message) == "start-busy") return Reason::Busy;
    if (std::string(message) == "start-controller") return Reason::Controller;
    if (std::string(message) == "start-config") return Reason::Config;
    if (std::string(message) == "start-runtime") return Reason::Runtime;
    if (std::string(message) == "start-xenia-profile") return Reason::XeniaProfile;
    if (std::string(message) == "start-backup") return Reason::Backup;
    if (std::string(message) == "start-failed") return Reason::Failed;
    return Reason::None;
}
}
