from app import create_app
from app.services.detector import start_loading

app = create_app()

if __name__ == "__main__":
    start_loading()
    app.run(host="0.0.0.0", port=5000)
