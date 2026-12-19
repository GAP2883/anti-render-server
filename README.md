# My Mobile Render Cloud

A local-first, Render-inspired hosting control panel for Android using Termux. This is a phone-hosted starter, not a replacement for Render's global cloud infrastructure.

## Included
- Local dashboard and host metrics
- Configurable service start/stop/restart
- Per-service log capture
- Loopback-only binding by default
- Safe foundation for future GitHub deployment and tunnel support

Octop and Termux Bridge are treated as existing external services. This project does not modify their files or settings, and does not guess their launch commands.

## Install in Termux
    pkg update
    pkg install python git -y
    git clone https://github.com/GAP2883/my-mobile-render-cloud.git
    cd my-mobile-render-cloud
    bash scripts/install-termux.sh

## Start
    bash scripts/start.sh

Open http://127.0.0.1:8765 on the phone.

## Service configuration
The installer creates config/services.json from config/services.example.json. Edit it to register services you have verified. Each service uses a command argument array, working directory, and log file. Do not put secrets in this file.

## Security and Android limits
The dashboard listens only on 127.0.0.1. Do not expose it publicly without authentication, HTTPS, and reviewed access controls. Android battery optimization, Doze, memory pressure, and vendor restrictions can stop background processes; 24/7 uptime is not guaranteed.

## Roadmap
1. Local host dashboard and service lifecycle
2. Persistent process tracking and richer logs
3. GitHub-based app deployment
4. Python and Node.js build/run profiles
5. Authenticated remote access and tunnel support
6. Octop and Termux Bridge integration after verifying their live interfaces

License: MIT
