FROM public.ecr.aws/lambda/python:3.13

COPY requirements.txt ${LAMBDA_TASK_ROOT}/
RUN pip install --no-cache-dir -r ${LAMBDA_TASK_ROOT}/requirements.txt

COPY shared.py ${LAMBDA_TASK_ROOT}/
COPY census_geocoder_geographies.py ${LAMBDA_TASK_ROOT}/
COPY census_data_api_acs5.py ${LAMBDA_TASK_ROOT}/
COPY overpass_roads.py ${LAMBDA_TASK_ROOT}/
COPY overpass_emergency_pois.py ${LAMBDA_TASK_ROOT}/
COPY overpass_shelter_nodes.py ${LAMBDA_TASK_ROOT}/
COPY fema_nss_shelter_locations.py ${LAMBDA_TASK_ROOT}/
COPY preprocess_roads.py ${LAMBDA_TASK_ROOT}/
COPY build_zone_profiles.py ${LAMBDA_TASK_ROOT}/
COPY city_data_fetcher.py ${LAMBDA_TASK_ROOT}/

CMD ["city_data_fetcher.lambda_handler"]
