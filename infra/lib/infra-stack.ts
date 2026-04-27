import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as ecr from 'aws-cdk-lib/aws-ecr';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as apigateway from 'aws-cdk-lib/aws-apigateway';
import * as secretsmanager from 'aws-cdk-lib/aws-secretsmanager';

/** Tag for the simulation-planner image in the shared Lambda images repo (CrisisResponseSwarmEcrStack). */
const SIMULATION_PLANNER_IMAGE_TAG = 'simulation-planner';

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

    // Lambda expects SecretString to be JSON: json.loads(...)["ANTHROPIC_API_KEY"] (see simulation_planner.py).
    // Initial value is JSON with a generated placeholder; replace ANTHROPIC_API_KEY in Secrets Manager with your real key.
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
      },
    });

    anthropicApiKeySecret.grantRead(simulationPlannerLambda);
    simulationMetadataTable.grantWriteData(simulationPlannerLambda);
    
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
  }
}
