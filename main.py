import sys
from PySide6.QtWidgets import QApplication
from ui.main_window import MainWindow
import app_io.env as env

def main():
    # Load environment variables
    env.load_env_file()
    
    app = QApplication(sys.argv)
    
    window = MainWindow()
    window.show()
    
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
