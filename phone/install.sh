#!/data/data/com.termux/files/usr/bin/sh
# Run once in Termux, inside this folder:  sh install.sh
set -e
cd "$(dirname "$(readlink -f "$0")")"
pkg install -y python python-numpy python-onnxruntime util-linux
pip install wyoming==1.12.0 inflect==7.6.0
# Only its reading rules are used; its dependencies (PyTorch and others) aren't needed.
pip install --no-deps style-bert-vits2==2.5.0
# The speed test may have left the large language model behind already.
[ -f language.onnx ] || mv ~/glados-pixel/language.onnx . || { echo "language.onnx is missing"; exit 1; }
chmod +x start.sh open-ava.sh
mkdir -p ~/.termux/boot
ln -sf "$PWD/start.sh" ~/.termux/boot/glados-voice
ln -sf "$PWD/open-ava.sh" ~/.termux/boot/open-ava   # does nothing without the app
echo "Installed. Start her with:  sh start.sh &"
