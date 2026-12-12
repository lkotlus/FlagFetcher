FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1 \
    PIP_BREAK_SYSTEM_PACKAGES=1 \
    LANG=C.UTF-8

RUN apt-get update && apt-get install -y --no-install-recommends \
        bash coreutils findutils file less grep sed gawk bc dos2unix tree jq xmlstarlet html2text \
        ripgrep fd-find hexyl xxd bsdextrautils bsdmainutils moreutils parallel rlwrap expect \
        vim-tiny nano sqlite3 procps psmisc lsof time \
        ca-certificates curl wget git openssl \
        build-essential gcc g++ gcc-multilib g++-multilib clang lld llvm cmake pkg-config make \
        nasm yasm swig python3 python3-dev python3-pip python3-venv \
        libssl-dev libffi-dev libgmp-dev libmpfr-dev libmpc-dev \
        ruby ruby-dev nodejs npm openjdk-21-jdk-headless \
    && rm -rf /var/lib/apt/lists/*

RUN apt-get update && apt-get install -y --no-install-recommends \
        unzip zip p7zip-full unar unrar-free arj lhasa cabextract zpaq \
        xz-utils bzip2 gzip lzip lz4 zstd cpio rpm2cpio squashfs-tools sharutils \
        fcrackzip pdfcrack \
    && rm -rf /var/lib/apt/lists/*

RUN apt-get update && apt-get install -y --no-install-recommends \
        binutils binutils-multiarch elfutils patchelf upx-ucl \
        gdb gdb-multiarch gdbserver strace ltrace valgrind \
        radare2 qemu-user-static libc6-dbg \
        apktool procyon-decompiler wabt binaryen \
    && rm -rf /var/lib/apt/lists/*

RUN apt-get update && apt-get install -y --no-install-recommends \
        binwalk sleuthkit testdisk foremost scalpel ewf-tools afflib-tools extundelete ext4magic \
        dc3dd gddrescue qemu-utils e2fsprogs dosfstools mtools ntfs-3g exfatprogs hfsprogs \
        btrfs-progs xfsprogs gdisk fdisk kpartx \
        libvshadow-utils libbde-utils libfvde-utils libevtx-utils libregf-utils regripper dislocker \
        poppler-utils qpdf mupdf-tools pdftk-java \
    && rm -rf /var/lib/apt/lists/*

RUN apt-get update && apt-get install -y --no-install-recommends \
        steghide outguess stegsnow pngcheck pngtools exiv2 jpeginfo libimage-exiftool-perl \
        imagemagick graphicsmagick ffmpeg sox libsox-fmt-all multimon-ng minimodem \
        libmhash-dev libmcrypt-dev libjpeg-dev zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

RUN apt-get update && apt-get install -y --no-install-recommends \
        tshark tcpdump wireshark-common tcpflow ngrep nmap ncat socat netcat-openbsd \
        dnsutils iproute2 net-tools telnet \
    && rm -rf /var/lib/apt/lists/*

RUN apt-get update && apt-get install -y --no-install-recommends \
        pari-gp gmp-ecm john hashcat pocl-opencl-icd \
    && rm -rf /var/lib/apt/lists/*

RUN pip3 install \
        "capstone<6" pwntools pyelftools lief pefile dnfile r2pipe ropgadget ropper \
        unicorn keystone-engine angr xdis \
        pycryptodome cryptography gmpy2 sympy z3-solver ecdsa owiener base58 bitarray \
        python-evtx regipy volatility3 oletools olefile msoffcrypto-tool pdfminer.six pypdf \
        scapy dpkt pyshark yara-python python-magic hachoir construct kaitaistruct \
        pyzipper py7zr rarfile name-that-hash hashid jsbeautifier \
        pillow numpy scipy matplotlib opencv-python-headless

RUN gem install zsteg

RUN git clone --depth 1 https://github.com/zrax/pycdc /tmp/pycdc \
    && cmake -S /tmp/pycdc -B /tmp/pycdc/build -DCMAKE_BUILD_TYPE=Release \
    && make -C /tmp/pycdc/build -j"$(nproc)" \
    && install /tmp/pycdc/build/pycdc /tmp/pycdc/build/pycdas /usr/local/bin/ \
    && rm -rf /tmp/pycdc

RUN git clone --depth 1 https://github.com/RickdeJager/stegseek /tmp/stegseek \
    && cmake -S /tmp/stegseek -B /tmp/stegseek/build -DCMAKE_BUILD_TYPE=Release \
    && make -C /tmp/stegseek/build -j"$(nproc)" \
    && make -C /tmp/stegseek/build install \
    && rm -rf /tmp/stegseek

RUN git clone --depth 1 https://github.com/RsaCtfTool/RsaCtfTool /opt/RsaCtfTool \
    && python3 -m venv /opt/RsaCtfTool/venv \
    && /opt/RsaCtfTool/venv/bin/pip install /opt/RsaCtfTool \
    && ln -s /opt/RsaCtfTool/venv/bin/RsaCtfTool /usr/local/bin/RsaCtfTool

RUN curl -fsSL -o /usr/local/bin/pyinstxtractor.py \
        https://raw.githubusercontent.com/extremecoders-re/pyinstxtractor/master/pyinstxtractor.py

ENV DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_NOLOGO=1 \
    DOTNET_ROOT=/usr/lib/dotnet
RUN apt-get update && apt-get install -y --no-install-recommends dotnet-sdk-8.0 \
    && rm -rf /var/lib/apt/lists/* \
    && dotnet tool install ilspycmd --version 9.1.0.7988 --tool-path /opt/dotnet-tools \
    && ln -s /opt/dotnet-tools/ilspycmd /usr/local/bin/ilspycmd \
    && ilspycmd --version

ARG GHIDRA_VERSION=11.3.2
ARG GHIDRA_DATE=20250415
RUN curl -fsSL -o /tmp/ghidra.zip \
        "https://github.com/NationalSecurityAgency/ghidra/releases/download/Ghidra_${GHIDRA_VERSION}_build/ghidra_${GHIDRA_VERSION}_PUBLIC_${GHIDRA_DATE}.zip" \
    && unzip -q /tmp/ghidra.zip -d /opt \
    && mv /opt/ghidra_${GHIDRA_VERSION}_PUBLIC /opt/ghidra \
    && ln -s /opt/ghidra/support/analyzeHeadless /usr/local/bin/analyzeHeadless \
    && rm /tmp/ghidra.zip

RUN mkdir -p /usr/share/wordlists \
    && curl -fsSL -o /usr/share/wordlists/rockyou.txt \
        https://github.com/brannondorsey/naive-hashcat/releases/download/data/rockyou.txt

RUN ln -s /usr/bin/fdfind /usr/local/bin/fd

WORKDIR /work
CMD ["sleep", "infinity"]
