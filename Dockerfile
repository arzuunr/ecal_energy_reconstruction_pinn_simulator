FROM python:3.9-slim

WORKDIR /app

# Copy requirements and install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application files
COPY app.py config.py database.py ecal_simulator_complete.py ./
COPY templates/ ./templates/
COPY cms_160518_01.gltf cms_160518_01.bin ./

# Expose port
EXPOSE 5001

# Set environment variables
ENV FLASK_APP=app.py
ENV PYTHONUNBUFFERED=1

# Run Flask app
CMD ["python", "app.py"]
