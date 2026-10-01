Cognitive AI Learning Companion

Privacy-Preserving, RAG-Based, Local AI Learning and Collaboration Platform

1. Project Vision

The Cognitive AI Learning Companion is a privacy-preserving, AI-powered learning platform designed to transform unstructured educational content into structured, interactive, and personalized learning experiences.

The platform will ingest YouTube lectures, local audio/video files, and PDF documents, process them using locally hosted AI models through Ollama, Whisper, and local embedding models, and generate learning resources such as summaries, notes, quizzes, flashcards, glossaries, knowledge graphs, and reports.

The platform will additionally implement a Retrieval-Augmented Generation (RAG) architecture that allows users to interact conversationally with individual lectures while grounding responses in the original source material.

A collaborative layer will allow users to connect using unique usernames, share educational resources, and communicate through private user-to-user conversations.

The system will be designed with three major objectives:

- Intelligent Learning — convert content into meaningful learning resources.

- Cognitive Learning — evaluate understanding using Bloom's Taxonomy and spaced repetition.

- Privacy-Preserving AI — perform core AI processing locally without requiring external commercial AI APIs.

2. Overall System Phases

I recommend dividing the project into 12 major phases.

Phase 1  → Requirement & System Analysis

Phase 2  → System Architecture & Infrastructure

Phase 3  → Multi-Source Content Ingestion

Phase 4  → Speech Processing & Document Processing

Phase 5  → AI Content Generation

Phase 6  → RAG Lecture Intelligence

Phase 7  → Cognitive Assessment & Adaptive Learning

Phase 8  → Knowledge Graph & Concept Intelligence

Phase 9  → User Management & Collaboration

Phase 10 → Analytics, Export & Personal Dashboard

Phase 11 → Security, Privacy & Enterprise Architecture

Phase 12 → Evaluation, Benchmarking & Research Validation

Phase 1 — Requirement Analysis & System Design

Objective

Define the functional, technical, academic, and security requirements of the platform.

1.1 Functional Requirements

The system should support:

- User registration and authentication

- Unique username-based user discovery

- YouTube URL ingestion

- Local audio/video upload

- PDF upload

- Automatic transcript generation

- AI-generated summaries

- Chapter detection

- Key-point extraction

- Glossary generation

- Flashcard generation

- Quiz generation

- Lecture reports

- Lecture-based conversational AI

- Timestamp-based source references

- Knowledge graph generation

- Bloom's Taxonomy assessments

- Spaced repetition

- Learning analytics

- PDF export

- Anki export

- User connections

- Material sharing

- Permission-based shared material access

- Private user-to-user chat

1.2 Non-Functional Requirements

The system should address:

- Privacy

- Security

- Reliability

- Scalability

- Maintainability

- Performance

- Availability

- Auditability

- Model reproducibility

- Explainability

- Data integrity

Deliverables

- Software Requirement Specification

- Use-case diagrams

- Functional requirements

- Non-functional requirements

- User stories

- System constraints

- Risk analysis

Phase 2 — Enterprise System Architecture

The platform should follow a modular architecture rather than building everything into one application.

Proposed Architecture

┌─────────────────────┐

│      Web Client      │

│   Learning Portal    │

└──────────┬──────────┘

│

REST / WebSocket

│

┌──────────▼──────────┐

│    API Gateway      │

└──────────┬──────────┘

│

┌─────────────────────┼─────────────────────┐

│                     │                     │

┌──────▼──────┐       ┌──────▼──────┐       ┌──────▼──────┐

│ User Service │       │Learning API │       │ Chat Service│

└─────────────┘       └──────┬──────┘       └─────────────┘

│

┌──────────▼──────────┐

│ Processing Pipeline │

└──────────┬──────────┘

│

┌──────────────────────┼─────────────────────┐

│                      │                     │

┌─────▼─────┐         ┌──────▼──────┐       ┌──────▼──────┐

│ Whisper   │         │   Ollama    │       │ Embeddings  │

│   ASR     │         │ Local LLM   │       │    Model    │

└───────────┘         └──────┬──────┘       └──────┬──────┘

│                     │

┌─────▼─────────────────────▼────┐

│          RAG Engine             │

└──────────────┬──────────────────┘

│

┌────────────────────┼───────────────────┐

│                    │                   │

┌─────▼─────┐       ┌──────▼──────┐    ┌──────▼──────┐

│ Vector DB │       │ Relational  │    │ Object      │

│           │       │ Database    │    │ Storage     │

└───────────┘       └─────────────┘    └─────────────┘

Enterprise architectural principles

- Modular services

- API-first architecture

- Asynchronous processing

- Queue-based background jobs

- Containerization

- Centralized logging

- Monitoring

- Role-based access control

- Encryption

- Audit logging

- Model abstraction layer

Phase 3 — Multi-Source Content Ingestion

The system will support multiple educational sources.

3.1 YouTube

User provides:

YouTube URL

↓

Video validation

↓

Metadata extraction

↓

Caption availability check

↓

Caption available?

/ \

Yes  No

│    │

Transcript  Whisper

│    │

└────┘

↓

Processing Pipeline

The system should preserve:

- Video title

- Channel

- Duration

- Thumbnail

- Description

- Transcript

- Timestamp information

- Source URL

3.2 Local Audio/Video

Supported formats can include:

- MP4

- MKV

- AVI

- MOV

- MP3

- WAV

- M4A

Pipeline:

Upload

↓

File Validation

↓

Metadata Extraction

↓

Audio Extraction

↓

Whisper

↓

Timestamped Transcript

3.3 PDF

Pipeline:

PDF Upload

↓

Document Validation

↓

Text Extraction

↓

OCR if required

↓

Page Segmentation

↓

Chunking

↓

Embedding

Important improvement: retain page numbers and source locations, not just extracted text.

Phase 4 — Speech & Document Intelligence

This phase converts raw content into machine-readable knowledge.

Speech Processing

Use local Whisper for:

- Speech-to-text

- Timestamp generation

- Segment detection

- Speaker information where supported

- Transcript normalization

Example:

00:00–02:15 → Introduction

02:15–08:40 → OSI Model

08:40–15:20 → Physical Layer

15:20–22:10 → Data Link Layer

Document Processing

PDF processing should identify:

- Headings

- Paragraphs

- Tables

- Lists

- Figures

- Page numbers

- References

Semantic Chunking

Instead of blindly splitting every 500 tokens:

Document

↓

Structural segmentation

↓

Semantic segmentation

↓

Chunk creation

↓

Metadata attachment

Each chunk should contain metadata such as:

document_id

lecture_id

chapter_id

page_number

timestamp_start

timestamp_end

source_type

topic

This becomes extremely important for RAG.

Phase 5 — AI Learning Material Generation

This is the primary AI generation layer.

5.1 Summary Generation

Generate multiple levels:

Executive Summary

Short overview.

Detailed Summary

Concept-oriented explanation.

Chapter Summary

Summary of each identified chapter.

Key Points

Important facts and concepts.

5.2 Automatic Chapter Detection

The AI should identify topic boundaries.

Example:

Lecture

│

├── Introduction

├── Network Fundamentals

├── OSI Model

├── TCP/IP Model

├── Routing

├── Switching

└── Conclusion

Each chapter should maintain links to:

- Transcript

- Timestamp

- Summary

- Concepts

- Questions

- Flashcards

5.3 Glossary

Automatically identify technical terminology.

Example:

Term: OSPF

Definition:

Open Shortest Path First is a link-state routing protocol...

First Mention:

12:42

Related Concepts:

OSPF Area

LSA

SPF

Router ID

5.4 Flashcard Generation

Generate cards using different cognitive levels.

Example:

Remember

Understand

Apply

Analyze

Evaluate

Cards should contain source references so that the user can trace the answer back to the lecture.

5.5 Quiz Generation

Question types:

- MCQ

- True/False

- Fill in the blank

- Short answer

- Scenario-based

- Conceptual

- Application-based

Difficulty:

Easy

Medium

Hard

Expert

Phase 6 — RAG-Based Lecture Intelligence

This should be one of the core research components of your Master's project.

Instead of allowing the LLM to answer from its general knowledge:

User Question

↓

Query Embedding

↓

Vector Search

↓

Relevant Lecture Chunks

↓

Context Construction

↓

Ollama LLM

↓

Grounded Answer

↓

Source References

Example

User:

"Why does TCP use a three-way handshake?"

System retrieves relevant lecture segments:

[12:32–13:40]

[15:12–16:05]

Response:

According to the lecture, TCP uses the three-way handshake to establish a reliable connection and synchronize sequence numbers.

Then provide:

Sources:

▶ 12:32

▶ 15:12

For PDFs:

Sources:

Page 14

Page 16

RAG Evaluation

Measure:

- Retrieval precision

- Retrieval recall

- Context relevance

- Faithfulness

- Answer correctness

- Hallucination rate

- Citation accuracy

Phase 7 — Bloom's Taxonomy & Adaptive Learning

This makes the project considerably more academically interesting.

The platform should classify generated questions into:

Bloom's Taxonomy

CREATE

↑

EVALUATE

↑

ANALYZE

↑

APPLY

↑

UNDERSTAND

↑

REMEMBER

Example

Remember

What is OSPF?

Understand

Explain why OSPF is considered a link-state protocol.

Apply

Configure an OSPF network for the given topology.

Analyze

Identify why the following OSPF adjacency is failing.

Evaluate

Compare OSPF and RIP for this network design.

Create

Design a routing architecture for the given enterprise network.

This allows you to demonstrate that the platform isn't merely generating summaries—it is supporting progressive cognitive learning.

Phase 8 — Spaced Repetition Engine

Implement the SM-2 algorithm for flashcard scheduling.

Track:

Card

↓

Review

↓

User Rating

↓

Ease Factor

↓

Interval

↓

Next Review Date

Store:

- Number of reviews

- Successful reviews

- Failed reviews

- Ease factor

- Current interval

- Next review date

- Retention statistics

Dashboard example:

Today's Review

Due:             24 cards

New:              8 cards

Learning:        13 cards

Mastered:        42 cards

Retention:       87%

This gives the system a genuine learning analytics component.

Phase 9 — Knowledge Graph

Generate relationships between concepts.

Example:

TCP

/   \

/     \

Connection  Reliability

│           │

↓           ↓

3-Way HS      ACK

│           │

└─────┬─────┘

↓

Flow Control

Nodes:

- Concepts

- Terms

- Topics

- People

- Technologies

Edges:

- Related to

- Depends on

- Part of

- Example of

- Prerequisite of

- Contrasts with

The graph can also be used by the RAG system to improve contextual retrieval.

Phase 10 — User & Collaboration System

This is where your project becomes more than a single-user AI study application.

User Identity

Each user gets:

User ID

Username

Display Name

Profile

Username must be unique.

Connection System

User A

│

Search username

↓

User B

│

Connection Request

↓

Accept / Reject

Connection states:

Pending

Accepted

Rejected

Blocked

10.1 Material Sharing

Users can share:

- Reports

- Summaries

- Notes

- Flashcards

- Quizzes

- Knowledge graphs

- Lectures

Permissions:

View

Interact

Copy

Download

Reshare

Edit

The owner controls permissions.

Example:

Network Security Notes

Shared with:

Rahul

Permissions:

✓ View

✓ Quiz

✓ Flashcards

✗ Edit

✗ Reshare

✗ Download

10.2 User-to-User Chat

Private messaging:

User A

│

│ Message

↓

User B

Chat can support references to learning material:

"Can you explain the third concept from the lecture?"

The system could attach:

Lecture: OSPF Fundamentals

Timestamp: 18:42

This creates a bridge between communication and learning content.

Phase 11 — Personal Learning Dashboard

The dashboard should provide a centralized learning overview.

Dashboard

─────────────────────────────────────

Cognitive AI Companion

─────────────────────────────────────

Lectures                27

Study Hours             42.5

Quiz Accuracy           86%

Flashcard Retention     89%

Topics Completed        63

Reviews Due             18

─────────────────────────────────────

Recent Lectures

Recent Quizzes

Upcoming Reviews

Learning Progress

Weak Concepts

Recommended Revision

─────────────────────────────────────

Analytics

Track:

- Learning time

- Topic completion

- Quiz accuracy

- Question difficulty

- Flashcard retention

- Weak concepts

- Revision frequency

- Cognitive-level performance

- Learning consistency

Phase 12 — Security & Privacy Architecture

Because your project explicitly claims privacy-preserving AI, this deserves its own major phase.

Data Protection

Implement:

- Password hashing

- Encryption in transit

- Encryption at rest

- Secure session management

- JWT/session security

- RBAC

- Input validation

- File validation

- API rate limiting

- Audit logging

- Access control

AI Privacy

Core processing:

User Data

↓

Local Processing

↓

Local Whisper

↓

Local Embeddings

↓

Local Vector DB

↓

Local Ollama

No educational content needs to be sent to external AI providers.

Privacy Model

Clearly separate:

User Data

Lecture Data

Generated Data

Shared Data

System Data

Audit Data

A particularly important enterprise feature would be tenant isolation, allowing the architecture to eventually support:

University A

│

├── Users

├── Courses

└── Content

University B

│

├── Users

├── Courses

└── Content

Phase 13 — Export & Interoperability

PDF Export

Generate:

Study Guide

├── Title

├── Summary

├── Chapters

├── Key Concepts

├── Glossary

├── Questions

└── References

Anki Export

Export flashcards in Anki-compatible format.

Maintain:

- Front

- Back

- Tags

- Source

- Chapter

- Difficulty

Phase 14 — AI Evaluation & Academic Research

This is critical for the Master's dissertation.

You shouldn't simply say:

"The AI generated good summaries."

You need measurable evidence.

Evaluation Framework

Text Generation

Measure:

ROUGE

For similarity with reference summaries.

BERTScore

For semantic similarity.

RAG

Measure:

- Context relevance

- Context precision

- Context recall

- Answer faithfulness

- Citation correctness

Hallucination

Create a test dataset containing:

Question

Expected Answer

Source Evidence

AI Answer

Then classify:

Supported

Partially Supported

Unsupported

Hallucinated

Performance Benchmarking

Measure:

Latency

Transcript Processing Time

Embedding Time

Retrieval Time

LLM Generation Time

Total Response Time

Hardware

Measure:

CPU utilization

GPU utilization

RAM consumption

VRAM consumption

Disk usage

Model Performance

Measure:

Tokens/sec

Time-to-first-token

Total generation time

Context length

This gives you real experimental data rather than subjective claims.

Phase 15 — Enterprise Observability

Add a proper monitoring layer.

Monitor:

API Requests

AI Processing Jobs

Failed Jobs

RAG Queries

LLM Latency

Queue Length

CPU

RAM

GPU

Storage

Database

Vector DB

Logging should include:

Timestamp

User ID

Request ID

Service

Operation

Status

Latency

Error

Use a correlation/request ID across services.

Example:

REQ-2026-001234

API

↓

Processing Service

↓

Embedding Service

↓

Vector DB

↓

Ollama

↓

Response

This is an excellent enterprise-level addition.

Phase 16 — Testing & Quality Assurance

Create multiple testing layers.

Unit Testing

Test individual components.

Integration Testing

Test:

YouTube → Transcript → AI → Database

RAG Testing

Test retrieval independently from generation.

Security Testing

Test:

- Unauthorized access

- Broken access control

- File upload vulnerabilities

- Injection

- Session security

- Permission bypass

Performance Testing

Test:

1 user

10 users

50 users

100 users

Measure latency and resource consumption.

Final End-to-End Workflow

Your complete system can be represented as:

USER

│

▼

┌─────────────────┐

│ Web Application │

└────────┬────────┘

│

▼

┌──────────────┐

│ API Gateway  │

└──────┬───────┘

│

┌────────────────┼────────────────┐

│                │                │

▼                ▼                ▼

YouTube          PDF/File          Users

Ingestion        Ingestion       & Chat

│                │                │

└────────────┬───┴────────────────┘

▼

┌───────────────────┐

│ Content Processor │

└─────────┬─────────┘

│

┌─────────┴──────────┐

▼                    ▼

Whisper             PDF Parser

│                    │

└──────────┬─────────┘

▼

┌──────────────┐

│ Chunking     │

│ + Metadata   │

└──────┬───────┘

│

▼

Embeddings

│

▼

Vector Store

│

┌────────────┴────────────┐

│                         │

▼                         ▼

RAG Question              AI Generation

│                         │

▼                         ▼

Ollama LLM            Study Resources

│                 ┌───────┼────────┐

│                 │       │        │

▼                 ▼       ▼        ▼

Answer              Notes  Quiz   Flashcards

│

▼

Source/Timestamp

│

▼

┌──────────────────┐

│ Learning Engine  │

├──────────────────┤

│ Bloom Taxonomy   │

│ SM-2             │

│ Analytics        │

│ Knowledge Graph  │

└────────┬─────────┘

│

▼

Personal Dashboard

│

┌───────────┴───────────┐

▼                       ▼

Export/Download         Collaboration

│

┌───────┼────────┐

▼       ▼        ▼

Share    Chat    Connect

Recommended Master's-Level Project Structure

For your dissertation/report, I would structure it as:

Chapter 1 — Introduction

- Background

- Problem statement

- Motivation

- Research gap

- Objectives

- Scope

- Contributions

Chapter 2 — Literature Review

- AI in education

- LLMs

- RAG

- Speech recognition

- Knowledge graphs

- Bloom's Taxonomy

- Spaced repetition

- Privacy-preserving AI

- Existing learning platforms

Chapter 3 — Requirements & System Analysis

- Functional requirements

- Non-functional requirements

- Use cases

- Constraints

- Feasibility analysis

Chapter 4 — System Architecture

- Overall architecture

- Component architecture

- Data flow

- AI pipeline

- RAG architecture

- Database architecture

- Security architecture

Chapter 5 — Implementation

- Frontend

- Backend

- Database

- Whisper

- Ollama

- Embeddings

- Vector database

- RAG

- Knowledge graph

- SM-2

- Collaboration

Chapter 6 — AI Methodology

- Chunking

- Embedding strategy

- Retrieval

- Prompt engineering

- Context construction

- Generation

- Hallucination mitigation

Chapter 7 — Evaluation Methodology

- Dataset

- Experimental setup

- Hardware

- Models

- Metrics

- Baselines

- Test cases

Chapter 8 — Results & Analysis

- ROUGE

- BERTScore

- Faithfulness

- Hallucination

- Retrieval accuracy

- Latency

- Memory

- Tokens/sec

- User evaluation

Chapter 9 — Security & Privacy

- Threat model

- Authentication

- Authorization

- Data protection

- Local AI architecture

- Access control

- Sharing security

Chapter 10 — Conclusion & Future Work

- Findings

- Contributions

- Limitations

- Future improvements

One important change I'd make

Don't position this merely as "an AI study-material generator."

That undersells the project.

Your stronger research positioning is:

A privacy-preserving, locally deployed cognitive learning platform that combines multimodal content processing, retrieval-augmented generation, cognitive assessment, spaced repetition, knowledge graphs, and collaborative learning within a unified architecture.

That gives you three distinct layers of contribution:

COGNITIVE AI

│

┌─────────────┼─────────────┐

│             │             │

AI Knowledge   Cognitive      Collaborative

Processing     Learning       Learning

│             │             │

RAG       Bloom + SM2     Sharing + Chat

│             │             │

└─────────────┼─────────────┘

│

Privacy Layer

│

Local Ollama/Whisper

That distinction matters academically: the AI generation, cognitive-learning mechanisms, collaboration model, and privacy-preserving local architecture can each be evaluated independently, rather than having one giant "AI project" whose success is impossible to measure cleanly.
