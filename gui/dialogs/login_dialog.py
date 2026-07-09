"""
gui/dialogs/login_dialog.py — Engineer authentication dialog.

Extracted from main.py's LoginDialog class. Credentials come from config.
"""

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLabel, QLineEdit, QPushButton,
)

from config.constants import ENGINEER_USERNAME, ENGINEER_PASSWORD


class LoginDialog(QDialog):
    """Secure Shop-Floor Authentication Portal."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Engineer Access Portal")
        self.setFixedWidth(360)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        header_title = QLabel("ENGINEERING AUTHENTICATION REQUIRED")
        header_title.setStyleSheet(
            "font-size: 13px; font-weight: bold; color: #24292f;"
        )
        layout.addWidget(header_title)

        form_layout = QFormLayout()
        form_layout.setSpacing(8)

        self.username_input = QLineEdit(ENGINEER_USERNAME)
        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)

        lbl_user = QLabel("USER ID")
        lbl_user.setProperty("class", "StatusLabelText")
        lbl_pass = QLabel("PASSWORD")
        lbl_pass.setProperty("class", "StatusLabelText")

        form_layout.addRow(lbl_user, self.username_input)
        form_layout.addRow(lbl_pass, self.password_input)
        layout.addLayout(form_layout)

        self.error_label = QLabel("ACCESS DENIED: Invalid Engineering Credentials.")
        self.error_label.setStyleSheet(
            "color: #cf222e; background-color: #ffebe9; padding: 6px; font-weight: bold;"
        )
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        btn_layout = QHBoxLayout()
        cancel_btn = QPushButton("Abort")
        cancel_btn.setProperty("class", "ActionSecondaryButton")
        submit_btn = QPushButton("Authorize")
        submit_btn.setProperty("class", "ActionStartButton")

        cancel_btn.clicked.connect(self.reject)
        submit_btn.clicked.connect(self.handle_login)

        btn_layout.addWidget(cancel_btn)
        btn_layout.addWidget(submit_btn)
        layout.addLayout(btn_layout)

    def handle_login(self):
        """Validate credentials against config."""
        if (self.username_input.text().strip() == ENGINEER_USERNAME
                and self.password_input.text() == ENGINEER_PASSWORD):
            self.accept()
        else:
            self.error_label.setVisible(True)
