import pytesseract
from PIL import Image

# Tell Python where the Tesseract program is installed
pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

image = Image.open("sample_bill.jpg")
print(pytesseract.image_to_string(image))