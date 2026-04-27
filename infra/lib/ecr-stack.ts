import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as ecr from 'aws-cdk-lib/aws-ecr';

export class CrisisResponseSwarmEcrStack extends cdk.Stack {
  /** Shared ECR repository for all Lambda container images (distinguish functions by image tag). */
  public readonly lambdaImagesRepository: ecr.Repository;

  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    this.lambdaImagesRepository = new ecr.Repository(this, 'LambdaImagesRepository', {
      repositoryName: 'crisis-response-swarm/lambda-images',
      imageScanOnPush: true,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
      emptyOnDelete: true,
    });

    new cdk.CfnOutput(this, 'LambdaImagesEcrRepositoryUri', {
      value: this.lambdaImagesRepository.repositoryUri,
      description:
        'Push Lambda images here',
    });
  }
}
