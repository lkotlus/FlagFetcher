FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        bash coreutils file binutils xxd bsdmainutils less grep sed gawk \
        python3 python3-pip python3-dev build-essential \
        netcat-openbsd socat curl ca-certificates \
        unzip p7zip-full zstd xz-utils bzip2 \
        binwalk foremost libimage-exiftool-perl steghide pngcheck sleuthkit \
        tshark qpdf poppler-utils imagemagick sox ffmpeg \
        gdb strace ltrace radare2 \
        ruby \
    && gem install zsteg \
    && rm -rf /var/lib/apt/lists/*

RUN pip3 install --no-cache-dir --break-system-packages \
        pwntools pycryptodome gmpy2 sympy z3-solver \
        pillow numpy scapy

WORKDIR /work
CMD ["sleep", "infinity"]
