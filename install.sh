if [ ! -f "venv/pyvenv.cfg" ]; then python3 -m venv venv; source venv/bin/activate; fi

docker build -t flagfetcher-toolbox:latest docker/toolbox
pip install -r requirements.txt
