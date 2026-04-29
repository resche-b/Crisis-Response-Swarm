import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as ecr from 'aws-cdk-lib/aws-ecr';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as apigateway from 'aws-cdk-lib/aws-apigateway';
import * as secretsmanager from 'aws-cdk-lib/aws-secretsmanager';
import * as sqs from 'aws-cdk-lib/aws-sqs';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as lambdaEventSources from 'aws-cdk-lib/aws-lambda-event-sources';

/** Tag for the simulation-planner image in the shared Lambda images repo (CrisisResponseSwarmEcrStack). */
const SIMULATION_PLANNER_IMAGE_TAG = 'simulation-planner2';
/** Tag for the city-data-fetcher image in the shared Lambda images repo. */
const CITY_DATA_FETCHER_IMAGE_TAG = 'city-data-fetcher2';

export interface CrisisResponseSwarmStackProps extends cdk.StackProps {
  readonly lambdaImagesRepository: ecr.IRepository;
}

export class CrisisResponseSwarmStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: CrisisResponseSwarmStackProps) {
    super(scope, id, props);

    const simulationMetadataTable = new dynamodb.Table(this, 'SimulationMetadataTable', {
      tableName: 'SimulationMetadata',
      partitionKey: { name: 'simulation_id', type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });

    const cityDataFetchDlq = new sqs.Queue(this, 'CityDataFetchDlq', {
      queueName: 'crisis-response-swarm-city-data-fetch-dlq',
      retentionPeriod: cdk.Duration.days(14),
    });

    const cityDataFetchQueue = new sqs.Queue(this, 'CityDataFetchQueue', {
      queueName: 'crisis-response-swarm-city-data-fetch',
      visibilityTimeout: cdk.Duration.minutes(15),
      retentionPeriod: cdk.Duration.days(4),
      deadLetterQueue: {
        queue: cityDataFetchDlq,
        maxReceiveCount: 1,
      },
    });

    const cityDataBucket = new s3.Bucket(this, 'CityDataBucket', {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
      autoDeleteObjects: true,
    });


    const anthropicApiKeySecret = new secretsmanager.Secret(this, 'AnthropicApiKeySecret', {
      secretName: 'crisis-swarm/anthropic-api-key',
      description: 'JSON secret { "ANTHROPIC_API_KEY": "..." } for Crisis Swarm lambdas',
      generateSecretString: {
        secretStringTemplate: JSON.stringify({ ANTHROPIC_API_KEY: '' }),
        generateStringKey: 'ANTHROPIC_API_KEY',
        passwordLength: 48,
        excludeCharacters: '"@/\\',
      },
    });

    const simulationPlannerLambda = new lambda.DockerImageFunction(this, 'SimulationPlannerLambda', {
      code: lambda.DockerImageCode.fromEcr(props.lambdaImagesRepository, {
        tagOrDigest: SIMULATION_PLANNER_IMAGE_TAG,
      }),
      memorySize: 512,
      timeout: cdk.Duration.seconds(30),
      environment: {
        SIMULATION_METADATA_TABLE: simulationMetadataTable.tableName,
        ANTHROPIC_API_KEY_SECRET_ARN: anthropicApiKeySecret.secretArn,
        ANTHROPIC_MODEL: 'claude-sonnet-4-6',
        CITY_DATA_FETCH_QUEUE_URL: cityDataFetchQueue.queueUrl,
      },
    });

    const cityDataFetcherLambda = new lambda.DockerImageFunction(this, 'CityDataFetcherLambda', {
      code: lambda.DockerImageCode.fromEcr(props.lambdaImagesRepository, {
        tagOrDigest: CITY_DATA_FETCHER_IMAGE_TAG,
      }),
      memorySize: 3008,
      timeout: cdk.Duration.minutes(15),
      environment: {
        CITY_DATA_BUCKET_NAME: cityDataBucket.bucketName,
        SIMULATION_METADATA_TABLE: simulationMetadataTable.tableName,
      },
    });

    anthropicApiKeySecret.grantRead(simulationPlannerLambda);
    simulationMetadataTable.grantWriteData(simulationPlannerLambda);
    cityDataFetchQueue.grantSendMessages(simulationPlannerLambda);

    simulationMetadataTable.grantReadWriteData(cityDataFetcherLambda);
    cityDataBucket.grantReadWrite(cityDataFetcherLambda);
    cityDataFetchQueue.grantConsumeMessages(cityDataFetcherLambda);

    cityDataFetcherLambda.addEventSource(
      new lambdaEventSources.SqsEventSource(cityDataFetchQueue, {
        batchSize: 1,
      }),
    );
    
    const restApi = new apigateway.RestApi(this, 'CrisisSwarmRestApi', {
      restApiName: 'CrisisSwarmApi',
      deployOptions: { stageName: 'prod' },
      defaultCorsPreflightOptions: {
        allowOrigins: apigateway.Cors.ALL_ORIGINS,
        allowMethods: ['OPTIONS', 'POST'],
      },
    });

    const scenarioResource = restApi.root.addResource('scenario');
    scenarioResource.addMethod('POST', new apigateway.LambdaIntegration(simulationPlannerLambda));

    new cdk.CfnOutput(this, 'RestApiUrl', {
      value: restApi.url,
      description: 'Base URL for REST API',
    });

    new cdk.CfnOutput(this, 'SimulationMetadataTableName', {
      value: simulationMetadataTable.tableName,
      description: 'DynamoDB table name',
    });

    new cdk.CfnOutput(this, 'CityDataFetchQueueUrl', {
      value: cityDataFetchQueue.queueUrl,
      description: 'SQS for CityDataFetcherLambda',
    });

    new cdk.CfnOutput(this, 'CityDataFetchDlqUrl', {
      value: cityDataFetchDlq.queueUrl,
      description: 'DLQ for failed city data fetch jobs',
    });

    new cdk.CfnOutput(this, 'CityDataBucketName', {
      value: cityDataBucket.bucketName,
      description: 'S3 bucket for city data artifacts',
    });
  }
}
