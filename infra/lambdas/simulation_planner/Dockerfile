FROM public.ecr.aws/lambda/python:3.13

COPY requirements.txt ${LAMBDA_TASK_ROOT}/
RUN pip install --no-cache-dir -r ${LAMBDA_TASK_ROOT}/requirements.txt

COPY simulation_planner.py prompts.py ${LAMBDA_TASK_ROOT}/

CMD ["simulation_planner.lambda_handler"]
