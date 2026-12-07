import json
import os
import re
import boto3
from botocore.exceptions import ClientError

s3 = boto3.client('s3')
BUCKET = os.environ.get('LOG_BUCKET', 'pjsmidnightlabs')
KEY = re.compile(r'^agents/[^/]+/[^/]+/[^/]+\.json$')

def response(status, data):
    return {'statusCode': status, 'headers': {'content-type': 'application/json', 'cache-control': 'no-store'}, 'body': json.dumps(data, default=str)}

def handler(event, context):
    try:
        query = event.get('queryStringParameters') or {}
        if event.get('rawPath') == '/report':
            key = query.get('key', '')
            if not KEY.fullmatch(key):
                return response(400, {'error': 'Invalid report key'})
            obj = s3.get_object(Bucket=BUCKET, Key=key)
            with obj['Body'] as body:
                raw = body.read(2_000_001)
            if len(raw) > 2_000_000:
                return response(413, {'error': 'Report exceeds 2 MB'})
            data = json.loads(raw)
            if not isinstance(data, dict):
                return response(422, {'error': 'Expected a JSON object'})
            return response(200, data)
        if event.get('rawPath') == '/reports':
            result = []
            for page in s3.get_paginator('list_objects_v2').paginate(Bucket=BUCKET, Prefix='agents/'):
                for obj in page.get('Contents', []):
                    key = obj['Key']
                    if KEY.fullmatch(key):
                        _, project, agent, filename = key.split('/')
                        result.append({'key': key, 'project': project, 'agent': agent, 'filename': filename, 'modified': obj['LastModified'].isoformat(), 'size': obj['Size']})
            return response(200, sorted(result, key=lambda x: x['modified'], reverse=True))
        return response(404, {'error': 'Unknown route'})
    except ClientError as exc:
        code = exc.response.get('Error', {}).get('Code')
        return response(404 if code in ('NoSuchKey', '404') else 503, {'error': 'Report unavailable' if code in ('NoSuchKey', '404') else 'S3 access failed'})
    except (ValueError, UnicodeError):
        return response(422, {'error': 'Invalid JSON report'})
