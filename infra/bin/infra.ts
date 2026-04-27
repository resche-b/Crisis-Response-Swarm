#!/usr/bin/env node
import * as cdk from 'aws-cdk-lib';
import { CrisisResponseSwarmEcrStack } from '../lib/ecr-stack';
import { CrisisResponseSwarmStack } from '../lib/infra-stack';

const app = new cdk.App();
const ecrStack = new CrisisResponseSwarmEcrStack(app, 'CrisisResponseSwarmEcr', {
});

new CrisisResponseSwarmStack(app, 'CrisisResponseSwarmStack', {
  lambdaImagesRepository: ecrStack.lambdaImagesRepository,
});