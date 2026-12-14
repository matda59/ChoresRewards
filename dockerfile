# Dockerfile
FROM python:3.11-slim-bookworm

# Set the working directory
WORKDIR /app

# Copy the requirements file and install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the start.sh script and make it executable
COPY start.sh .
RUN chmod +x start.sh

# Copy the application code
COPY app.py .
COPY auth_guard.py .
COPY models.py .
COPY usage_stats.py .
COPY usage_page.py .
COPY telemetry.py .
COPY extensions.py .
COPY routes.py .
COPY quiz_questions.py .
COPY quiz_challenge.py .

# Copy routes package, static and templates directories
COPY routes /app/routes/
COPY static /app/static/
COPY templates /app/templates/
COPY stats/usage.json /app/stats/usage.json

# Expose the port the app runs on
EXPOSE 3000

# Use the start.sh script as the entry point
CMD ["./start.sh"]