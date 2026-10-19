import sys
import logging
from PyQt5.QtWidgets import QApplication

from ui.student_ui import StudentUI  

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

def main():
    """
    学生端应用程序入口
    """
    app = QApplication(sys.argv)
    
    app.setStyle("Fusion") 
    
    window = StudentUI()
    window.show()
    
    sys.exit(app.exec_())

if __name__ == '__main__':
    main()